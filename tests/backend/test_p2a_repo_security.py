# SPDX-License-Identifier: AGPL-3.0-only
"""P2a / AP-A02-02 (and AP-A02-03, AP-A02-07 as removed in S2): repository URL validation, git
hardening, the public-repository-only submission contract.

Unit tests of the shared boundary (services/repo_validation.py), API tests proving that refused
input never becomes a job (S2: the API never runs git; the worker clones), worker-boundary tests,
and real-git tests against LOCAL fixture
repositories (file:// and a loopback HTTP server inside the test container). Nothing here
contacts GitHub or any internal network endpoint.
"""
from __future__ import annotations

import http.server
import os
import re
import subprocess
import shutil
import threading
import uuid
from pathlib import Path

import pytest

from helpers import FAKE_GITHUB_PAT, job_payload, rq_fetch

pytestmark = pytest.mark.current

CANONICAL = "https://github.com/octo-org/hello-world"

ACCEPTED_URLS = [
    ("https://github.com/octo-org/hello-world", CANONICAL),
    ("https://github.com/octo-org/hello-world.git", CANONICAL),
    ("https://github.com/octo-org/hello-world/", CANONICAL),
    ("https://www.github.com/octo-org/hello-world", CANONICAL),
    ("https://GITHUB.com/octo-org/hello-world", CANONICAL),                       # host case neutralized
    ("https://github.com/octo-org/hello-world?x=1#frag", CANONICAL),               # dropped, rebuilt
    ("https://github.com/octo-org/hello-world/blob/main/a.py", CANONICAL),
    ("https://github.com/a-b/c.d_e-f", "https://github.com/a-b/c.d_e-f"),
]

# (input, expected detail) - each must be refused before any git call.
REFUSED_URLS = [
    ("http://169.254.169.254/latest/meta-data", "Repository URL must use HTTPS."),
    ("https://169.254.169.254/latest/meta-data", "Private or internal network repositories are not allowed."),
    ("https://10.0.0.5/a/b", "Private or internal network repositories are not allowed."),
    ("https://127.0.0.1/a/b", "Localhost repositories are not allowed."),
    ("https://localhost/a/b", "Localhost repositories are not allowed."),
    ("https://[::1]/a/b", "Localhost repositories are not allowed."),
    ("https://0x7f000001/a/b", "Only GitHub HTTPS repositories are supported at this time."),
    ("https://evil.example.com/a/b", "Only GitHub HTTPS repositories are supported at this time."),
    ("https://github.com.evil.example/a/b", "Only GitHub HTTPS repositories are supported at this time."),
    ("https://github.com./a/b", "Only GitHub HTTPS repositories are supported at this time."),
    ("https://gíthub.com/a/b", "Only GitHub HTTPS repositories are supported at this time."),          # IDN
    ("https://xn--gthub-zsa.com/a/b", "Only GitHub HTTPS repositories are supported at this time."),   # punycode
    ("https://github.com@evil.example/a/b", "Repository URL must not contain credentials."),
    ("https://user:pw@github.com/a/b", "Repository URL must not contain credentials."),
    ("https://x-access-token:ghp_x@github.com/a/b", "Repository URL must not contain credentials."),
    ("https://github.com:8443/a/b", "Repository URL must not specify a port."),
    ("https://github.com:443/a/b", "Repository URL must not specify a port."),
    ("http://github.com/a/b", "Repository URL must use HTTPS."),
    ("file:///etc/passwd", "Repository URL must use HTTPS."),
    ("git://github.com/a/b", "Repository URL must use HTTPS."),
    ("ssh://git@github.com/a/b", "Repository URL must use HTTPS."),
    ("git@github.com:a/b", "Repository owner or name contains unsupported characters."),
    ("ext::sh -c touch% /tmp/pwned", "Repository URL contains unsupported characters."),
    ("https://github.com\\@evil.example/a/b", "Repository URL contains unsupported characters."),
    ("https://github.com/a b/c", "Repository URL contains unsupported characters."),
    ("https://github.com/a/..", "Repository owner or name contains unsupported characters."),
    ("https://github.com/../a", "Repository owner or name contains unsupported characters."),
    ("a/../b", "Repository owner or name contains unsupported characters."),
    ("https://github.com/-o/r", "Repository owner or name contains unsupported characters."),
    ("https://github.com/o/r%2f..", "Repository owner or name contains unsupported characters."),
    ("https://github.com/only-owner", "Repository URL must be of the form https://github.com/owner/repo."),
    ("no-slash", "GitHub repo must be in 'owner/repo' format or a full URL"),
]

VALID_REFS = ["main", "feature/x", "v1.2.3", "release-1.0", "users/a_b", "0123456789abcdef0123",
              "aaf7195465ddfe743cda707cac0feacf70287ecd"]
INVALID_REFS = ["--upload-pack=touch /tmp/pwned", "-b", "../x", "a..b", "a//b", "/abs", "x.lock", "x/",
                ".hidden", "a/.b", "a b", "a\nb", "@{-1}", "ref~1", "ref^", "ref:x", "a\\b", "x" * 201]

INVALID_TOKENS = ["ghp_x@169.254.169.254/", "ghp_abc/def", "ghp_a b", "notatoken", "ghp_", "ghp_x:y",
                  "ghp_x#@evil.example"]

VALID_SUBPATHS = [("src", "src"), ("./src/", "src"), ("a/b", "a/b"), ("a//b/.", "a/b")]
INVALID_SUBPATHS = ["/etc", "../../etc", "a/../../b", "..", "..\\..\\etc", "C:\\Windows", "C:/x",
                    "\\\\server\\share", "~/x", "a\x00b", "a\\b"]


# --------------------------------------------------------------------------------------------- unit

@pytest.mark.parametrize("raw,canonical", ACCEPTED_URLS)
def test_canonical_url_accepts_and_rebuilds(raw, canonical):
    from services.repo_validation import canonical_github_url
    assert canonical_github_url(raw) == canonical


@pytest.mark.parametrize("raw,detail", REFUSED_URLS)
def test_url_refused_with_reason(raw, detail):
    from services.repo_validation import canonical_github_url, normalize_github_repo, RepoInputError
    with pytest.raises(ValueError) as ei:
        canonical_github_url(normalize_github_repo(raw)[0])
    assert str(ei.value) == detail
    if detail != "GitHub repo must be in 'owner/repo' format or a full URL":
        assert isinstance(ei.value, RepoInputError)


@pytest.mark.parametrize("ref", VALID_REFS)
def test_valid_refs(ref):
    from services.repo_validation import validate_git_ref
    assert validate_git_ref(ref) == ref


@pytest.mark.parametrize("ref", INVALID_REFS)
def test_invalid_refs(ref):
    from services.repo_validation import RepoInputError, validate_git_ref
    with pytest.raises(RepoInputError, match="Invalid branch, tag or commit reference."):
        validate_git_ref(ref)


def test_subpath_validators_and_the_url_embedded_token_are_gone():
    """No subpath anywhere, and never a token inside a clone URL (the old _build_auth_url: a token such as
    "ghp_x@169.254.169.254/" could re-point the clone host). A token is validated by shape and sent as a
    header (tests/backend/test_private_repos.py)."""
    import services.repo_clone as rc
    import services.repo_validation as rv
    assert not any(hasattr(rv, n) for n in ("validate_subpath", "validate_repo_request_or_raise"))
    assert hasattr(rv, "validate_github_token") and not hasattr(rc, "_build_auth_url")


# ---------------------------------------------------------------------------------------------- API

def _no_jobs(db, user):
    from s0.models import Job
    db.expire_all()
    return db.query(Job).filter(Job.user_id == uuid.UUID(user.id)).count() == 0


@pytest.mark.parametrize("raw,detail", REFUSED_URLS)
def test_api_refuses_unsafe_repo(client, db, verified_user, raw, detail):
    r = client.post("/jobs/github", json=job_payload(raw), headers=verified_user.headers)
    assert r.status_code == 422, r.text
    assert r.json() == {"detail": detail, "error": "invalid_repository"}
    assert _no_jobs(db, verified_user)


@pytest.mark.parametrize("field,value", (
    [("branch", r) for r in ["--upload-pack=touch /tmp/pwned", "../x", "-b", "a..b", "@{-1}"]]
    + [("repo", "https://github.com/o/r/tree/--upload-pack=x"), ("repo", "https://github.com/o/r/commit/..")]
))
def test_api_refuses_unsafe_refs(client, db, verified_user, field, value):
    body = {"repo": value if field == "repo" else "octo-org/hello-world"}
    if field == "branch":
        body["branch"] = value
    r = client.post("/jobs/github", json=body, headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_repository", r.text
    assert _no_jobs(db, verified_user)


@pytest.mark.parametrize("field,value", (
    [("subpath", s) for s in INVALID_SUBPATHS + ["src"] if "\x00" not in s]
    + [("repo_spec", {"repo": "octo-org/hello-world"}), ("expected_tokens", 136), ("questions", ["q"])]
))
def test_api_refuses_removed_fields(client, db, verified_user, field, value):
    """Subpaths and the commercial/LLM fields are not part of the S2 contract: 422 (extra field), nothing
    created. (`github_token` IS part of it again: tests/backend/test_private_repos.py.)"""
    r = client.post("/jobs/github", json={"repo": "octo-org/hello-world", field: value}, headers=verified_user.headers)
    assert r.status_code == 422, r.text
    assert any(e["loc"] == ["body", field] and e["type"] == "extra_forbidden" for e in r.json()["detail"])
    assert _no_jobs(db, verified_user)


def test_api_stores_canonical_url_and_validated_ref(client, db, verified_user):
    from s0.models import Job
    r = client.post("/jobs/github", json=job_payload("https://WWW.GitHub.com/octo-org/hello-world.git?x=1",
                                                     branch="feature/x"), headers=verified_user.headers)
    assert r.status_code == 201, r.text
    job = db.get(Job, uuid.UUID(r.json()["id"]))
    assert (job.repo_url, job.branch) == (CANONICAL, "feature/x")
    assert rq_fetch(f"pviz-analysis-{job.id}-0").args == (str(job.id), 0)     # ids only


def test_api_takes_the_ref_from_a_tree_url(client, db, verified_user):
    from s0.models import Job
    r = client.post("/jobs/github", json=job_payload("https://github.com/octo-org/hello-world/tree/v1.2.3"),
                    headers=verified_user.headers)
    assert r.status_code == 201
    assert db.get(Job, uuid.UUID(r.json()["id"])).branch == "v1.2.3"


# ------------------------------------------------------------------------------- worker boundary

@pytest.fixture
def no_git(monkeypatch):
    import services.git_safe as gs
    import services.repo_clone as rc
    calls = []

    def _never(*a, **kw):
        calls.append(a)
        raise AssertionError("git must not run for refused input")
    for mod in (gs, rc):
        monkeypatch.setattr(mod, "run_git", _never)
    return calls


@pytest.mark.parametrize("url,branch", [
    ("https://evil.example/o/r", "main"),
    ("https://user:pw@github.com/o/r", "main"),
    ("http://169.254.169.254/x/y", None),
    (CANONICAL, "--upload-pack=touch /tmp/pwned"),
])
def test_worker_clone_helpers_revalidate(no_git, url, branch):
    from services import repo_clone
    with pytest.raises(RuntimeError, match="^Refusing to clone: "):
        repo_clone.clone_repo_to_temp(url, branch)
    if branch is None:
        with pytest.raises(RuntimeError, match="^Refusing to clone: "):
            repo_clone.resolve_default_branch(url)
    assert no_git == []


def test_worker_analysis_task_clones_through_the_validated_helper():
    import inspect
    import workers.analysis_task as at
    from services import repo_clone
    assert at.clone_repo_to_temp is repo_clone.clone_repo_to_temp
    assert "clone_repo_to_temp(" in inspect.getsource(at)


def _record_git(monkeypatch, *, ls_remote_out=b"ref: refs/heads/main\tHEAD\n"):
    import services.repo_clone as rc
    calls = []

    def fake(args, *, cwd=None, timeout, should_stop=None, token=None, watch=None, provider="github"):
        assert token is None, "a public clone carries no access token"      # a token is never part of `args`
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, stdout=ls_remote_out if args[0] == "ls-remote" else b"",
                                           stderr=b"")
    monkeypatch.setattr(rc, "run_git", fake)
    return calls


def test_clone_argument_vectors(monkeypatch, tmp_path):
    """User-derived values only after `--` (URL) or as validated option values (refs)."""
    import services.repo_clone as rc
    calls = _record_git(monkeypatch)
    d = rc.clone_repo_to_temp("https://www.github.com/octo-org/hello-world.git", "v1.0")
    shutil.rmtree(d, ignore_errors=True)
    assert calls == [["clone", "--depth", "1", "--single-branch", "--no-checkout", "--branch", "v1.0", "--", CANONICAL, d],
                     ["-C", d, "reset", "--hard", "-q", "HEAD"]]
    calls.clear()
    sha = "aaf7195465ddfe743cda707cac0feacf70287ecd"
    d = rc.clone_repo_to_temp(CANONICAL, sha)
    assert calls == [
        ["init", "-q", d],
        ["-C", d, "remote", "add", "--", "origin", CANONICAL],
        ["-C", d, "fetch", "--depth", "1", "--no-tags", "--", "origin", sha],
        ["-C", d, "checkout", "--detach", sha],
    ]
    calls.clear()
    d = rc.clone_repo_to_temp(CANONICAL)
    assert calls == [["ls-remote", "--symref", "--", CANONICAL, "HEAD"],
                     ["clone", "--depth", "1", "--single-branch", "--no-checkout", "--branch", "main", "--", CANONICAL, d],
                     ["-C", d, "reset", "--hard", "-q", "HEAD"]]


def test_unusual_remote_default_branch_is_not_passed_to_git(monkeypatch):
    import services.repo_clone as rc
    calls = _record_git(monkeypatch, ls_remote_out=b"ref: refs/heads/--upload-pack=x\tHEAD\n")
    d = rc.clone_repo_to_temp(CANONICAL)
    assert calls[-2] == ["clone", "--depth", "1", "--single-branch", "--no-checkout", "--", CANONICAL, d]


def test_git_runs_only_through_git_safe():
    """Static check over the application code (the vendored engines run their own tools, not git)."""
    root = Path("/app")
    offenders = []
    pattern = re.compile(r"""\[\s*["']git["']|Repo\.clone_from|from git import|import git\b|\.git\.(fetch|checkout)""")
    for p in list(root.glob("*.py")) + [p for d in ("api", "services", "workers", "schemas", "s0", "scripts")
                                        for p in (root / d).rglob("*.py")]:
        if p.name == "git_safe.py":
            continue
        if pattern.search(p.read_text(encoding="utf-8", errors="replace")):
            offenders.append(str(p))
    assert offenders == []


def test_hardened_environment(monkeypatch):
    import services.git_safe as gs
    monkeypatch.setenv("GIT_SSH_COMMAND", "touch /tmp/pwned")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'protocol.allow'='always'")
    monkeypatch.setenv("GIT_TEMPLATE_DIR", "/tmp/evil-templates")
    env = gs.hardened_env()
    assert "GIT_SSH_COMMAND" not in env and "GIT_CONFIG_PARAMETERS" not in env and "GIT_TEMPLATE_DIR" not in env
    cfg = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
    assert cfg["protocol.allow"] == "never" and cfg["protocol.https.allow"] == "always"
    assert cfg["http.followRedirects"] == "false" and cfg["core.hooksPath"] == "/dev/null"
    assert cfg["core.symlinks"] == "false" and cfg["submodule.recurse"] == "false"
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null" and env["GIT_ALLOW_PROTOCOL"] == "https"


def test_git_environment_carries_none_of_the_workers_secrets(monkeypatch):
    """The worker's environment holds the database URL, signing secret, storage keys and token key; git gets an
    allowlist (2026-12 security review: it used to inherit everything but GIT_*)."""
    import services.git_safe as gs
    secrets = {"DATABASE_URL": "postgresql://u:pw@db/x", "JWT_SECRET_KEY": "s" * 40, "AWS_SECRET_ACCESS_KEY": "k" * 40,
               "AWS_ACCESS_KEY_ID": "AK" * 8, "PVIZ_GITHUB_TOKEN_KEY": "t" * 44, "GITHUB_CLIENT_SECRET": "c" * 20,
               "PVIZ_SMTP_PASSWORD": "p" * 12, "VALKEY_URL": "redis://v:6379/0", "SOMETHING_NEW_AND_UNKNOWN": "x"}
    for k, v in secrets.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.internal:3128")
    monkeypatch.setenv("LANG", "C.UTF-8")
    for env in (gs.hardened_env(), gs.hardened_env("ghp_" + "a" * 36)):
        assert not set(secrets) & set(env), sorted(set(secrets) & set(env))
        assert not any(v in secrets.values() for v in env.values())
        assert env["PATH"] and env["HTTPS_PROXY"] == "http://proxy.internal:3128" and env["LANG"] == "C.UTF-8"
        assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"                 # the fixed hardening is still there
    monkeypatch.delenv("PATH")
    assert gs.hardened_env()["PATH"]                                   # git can still find its helpers


# -------------------------------------------------------------------- real git, local fixtures only

def _plain_git(*args, cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def fixture_repos(tmp_path):
    """origin: a.py, a symlink to /etc/passwd, a submodule entry, a tag; uploadpack allows any SHA."""
    sub = tmp_path / "sub"
    sub.mkdir()
    _plain_git("init", "-q", "-b", "main", str(sub))
    (sub / "s.py").write_text("s = 1\n")
    _plain_git("add", ".", cwd=sub)
    _plain_git("commit", "-q", "-m", "sub", cwd=sub)

    origin = tmp_path / "origin"
    origin.mkdir()
    _plain_git("init", "-q", "-b", "main", str(origin))
    (origin / "a.py").write_text("a = 1\n")
    os.symlink("/etc/passwd", origin / "passwd_link")
    _plain_git("add", ".", cwd=origin)
    _plain_git("-c", "protocol.file.allow=always", "submodule", "add", "-q", f"file://{sub}", "vendor/sub", cwd=origin)
    _plain_git("commit", "-q", "-m", "one", cwd=origin)
    first = _plain_git("rev-parse", "HEAD", cwd=origin)
    _plain_git("tag", "v1", cwd=origin)
    (origin / "b.py").write_text("b = 2\n")
    _plain_git("add", ".", cwd=origin)
    _plain_git("commit", "-q", "-m", "two", cwd=origin)
    _plain_git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=origin)
    _plain_git("config", "uploadpack.allowFilter", "true", cwd=origin)
    return {"origin": origin, "first": first, "tmp": tmp_path}


def test_git_refuses_non_https_transports(fixture_repos):
    """protocol.allow=never + https only: file://, ext:: and plain paths are refused by git itself."""
    from services.git_safe import run_git, stderr_text
    marker = fixture_repos["tmp"] / "pwned"
    for i, url in enumerate([f"file://{fixture_repos['origin']}", str(fixture_repos["origin"]),
                             f"ext::sh -c touch% {marker}", "git://127.0.0.1:9/x", "ssh://127.0.0.1:9/x"]):
        with pytest.raises(subprocess.CalledProcessError) as ei:
            run_git(["clone", "--depth", "1", "--", url, str(fixture_repos["tmp"] / f"c{i}")], timeout=30)
        assert re.search(r"transport '\w+' not allowed|not allowed", stderr_text(ei.value)), stderr_text(ei.value)
    assert not marker.exists()


def test_option_injection_is_inert_after_double_dash(fixture_repos):
    from services.git_safe import run_git
    marker = fixture_repos["tmp"] / "pwned"
    with pytest.raises(subprocess.CalledProcessError):
        run_git(["clone", "--", f"--upload-pack=touch {marker}", str(fixture_repos["tmp"] / "c")], timeout=30)
    assert not marker.exists()


@pytest.fixture
def allow_file_transport(monkeypatch):
    """TEST-ONLY widening of the allow-list so the real clone helpers can run against a local repo.
    Everything else in the hardened environment (no hooks, no symlinks, no submodules) stays on."""
    import services.git_safe as gs
    import services.repo_clone as rc
    monkeypatch.setattr(gs, "GIT_CONFIG", gs.GIT_CONFIG + (("protocol.file.allow", "always"),))
    monkeypatch.setitem(gs._FIXED_ENV, "GIT_ALLOW_PROTOCOL", "https:file")
    from services.repo_providers import GITHUB
    monkeypatch.setattr(rc, "canonical_repo", lambda u: (GITHUB, u))    # the URL check is tested above


def test_real_clone_branch_tag_commit_default(fixture_repos, allow_file_transport):
    import shutil
    from services import repo_clone
    url = f"file://{fixture_repos['origin']}"
    for ref, expect_b in [("main", True), ("v1", False), (fixture_repos["first"], False), (None, True)]:
        d = Path(repo_clone.clone_repo_to_temp(url, ref))
        try:
            assert (d / "a.py").is_file()
            assert (d / "b.py").exists() is expect_b, ref
            # core.symlinks=false: the link is a plain file holding the target path, never a link.
            assert not (d / "passwd_link").is_symlink()
            assert (d / "passwd_link").read_text() == "/etc/passwd"
            # submodules are never fetched
            assert not any((d / "vendor" / "sub").iterdir())
        finally:
            shutil.rmtree(d, ignore_errors=True)


def test_hooks_and_templates_never_execute(fixture_repos, allow_file_transport, monkeypatch):
    from services import repo_clone
    tpl = fixture_repos["tmp"] / "tpl" / "hooks"
    tpl.mkdir(parents=True)
    marker = fixture_repos["tmp"] / "hook-ran"
    hook = tpl / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(tpl.parent))
    d = repo_clone.clone_repo_to_temp(f"file://{fixture_repos['origin']}", "main")
    assert not marker.exists()
    import shutil
    shutil.rmtree(d, ignore_errors=True)


class _RedirectHandler(http.server.BaseHTTPRequestHandler):
    hits: list = []
    target = ""

    def do_GET(self):
        type(self).hits.append(self.path)
        self.send_response(301)
        self.send_header("Location", type(self).target + self.path)
        self.end_headers()

    def log_message(self, *a):
        pass


def test_redirects_are_not_followed(fixture_repos, monkeypatch):
    """A loopback HTTP server answers 301 to another loopback server; git must stop at the first."""
    import services.git_safe as gs
    monkeypatch.setitem(gs._FIXED_ENV, "GIT_ALLOW_PROTOCOL", "https:http")
    monkeypatch.setattr(gs, "GIT_CONFIG", gs.GIT_CONFIG + (("protocol.http.allow", "always"),))

    class Target(_RedirectHandler):
        hits = []

    class Redirector(_RedirectHandler):
        hits = []

    tgt = http.server.HTTPServer(("127.0.0.1", 0), Target)
    red = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
    Redirector.target = f"http://127.0.0.1:{tgt.server_port}"
    for s in (tgt, red):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        with pytest.raises(subprocess.CalledProcessError) as ei:
            gs.run_git(["ls-remote", "--", f"http://127.0.0.1:{red.server_port}/o/r.git"], timeout=30)
        assert "301" in gs.stderr_text(ei.value) or "redirect" in gs.stderr_text(ei.value).lower()
        assert Redirector.hits and Target.hits == []
    finally:
        for s in (tgt, red):
            s.shutdown()
            s.server_close()
