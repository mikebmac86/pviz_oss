#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Generate e2e/visual/config/pages.p6.json - the P6 (API v2) page states for the visual harness.

Built from the v2 mocks (mocks.s2.json, validated against the S2 OpenAPI document in P4b) plus
the P6 states the converted frontend needs. pages.json (P1, v1 mocks) is not touched.
usage: python3 make_pages_p6.py   (writes pages.p6.json next to this file)
"""
import copy
import json
from pathlib import Path

HERE = Path(__file__).parent
M = json.loads((HERE / "mocks.s2.json").read_text())
S = M["states"]
JOB = "00000000-0000-4000-8000-0000000000a1"


def st(*names):
    """Merge the named v2 mock states."""
    out = {}
    for n in names:
        out.update(copy.deepcopy(S[n]))
    return out


def job_json(**kw):
    j = copy.deepcopy(M["mock_sets"]["verified"]["/jobs/*"]["json"])
    j.update(kw)
    return j


SUBMIT = [{"fill": "#repo", "value": "pallets/flask"}, {"click": "button[type=submit]"}, {"wait": 1200}]
VERIFIED = {"mock_sets": ["verified"], "auth": True, "category": "app"}
EMPTY_JOBS = {"/jobs": {"status": 200, "json": {"total": 0, "items": []}}}
SLICE_GO = [{"wait_for": "#slice-source"}, {"click": "button:has-text('Generate slices')"}, {"wait": 2500}]
manifest = M["mock_sets"]["verified"]["/api/slices/*"]["json"]


def slice_seq(final):
    q = dict(manifest, status="queued", artifacts=[])
    return {"POST /api/slices": {"status": 200, "json": q},
            "/api/slices/*": {"sequence": [{"status": 200, "json": final}]}}


pages = [
    # ------------------------------------------------------------------ public
    *[{"slug": s, "path": p, "category": "public", "mock_sets": ["anonymous"]} for s, p in [
        ("home", "/"), ("demos", "/demos"), ("demo-flask", "/demos/flask"),
        ("showcase-archive", "/showcase/archive"),
        ("showcase-experiment", "/showcase/2026-07-repository-context-strategies-after-revision"),
        ("showcase-block", "/showcase/2026-04-scrapy-scc-refactor"),
        ("showcase-addendum", "/showcase/2026-10-scrapy-scc-refactor-reference-addendum"),
        ("blog", "/blog"), ("blog-post", "/blog/circular-dependencies-guide"),
        ("blog-post-long", "/blog/what-is-code-coupling-and-how-to-address-it"),
        ("about", "/publicabout"), ("faq", "/publicFAQ"), ("contact", "/publiccontact"),
        ("privacy", "/publicprivacy"), ("terms", "/publicterms"),
        # P1 states kept for before/after continuity (unchanged routes)
        ("demo-lobsters", "/demos/lobsters"),
        ("showcase-evidence", "/showcase/2026-07-repository-context-strategies-after-revision/evidence")]],
    {"slug": "demo-notfound", "path": "/demos/no-such-demo", "category": "error", "state": "not-found", "mock_sets": ["anonymous"]},
    {"slug": "blog-notfound", "path": "/blog/no-such-post", "category": "error", "state": "not-found", "mock_sets": ["anonymous"]},
    {"slug": "legacy-pricing", "path": "/pricing", "category": "redirect", "state": "retired-url", "mock_sets": ["anonymous"]},
    {"slug": "legacy-tokens-anon", "path": "/tokens", "category": "redirect", "state": "retired-url", "mock_sets": ["anonymous"]},
    {"slug": "notfound", "path": "/no-such-page", "category": "error", "state": "not-found", "mock_sets": ["anonymous"]},
    {"slug": "public-menu-open", "path": "/", "category": "navigation", "state": "menu-open", "mock_sets": ["anonymous"],
     "viewports": ["mobile", "small-mobile"], "actions": [{"click": "nav button[aria-controls]"}, {"wait": 400}]},
    # ------------------------------------------------------------------ auth
    {"slug": "login", "path": "/login", "category": "auth", "mock_sets": ["anonymous"]},
    {"slug": "login-error", "path": "/login", "category": "auth", "state": "error", "mock_sets": ["anonymous"],
     "mocks": st("login-invalid"),
     "actions": [{"fill": "#email", "value": "synthetic.user@example.test"}, {"fill": "#password", "value": "wrong-password"},
                 {"click": "button[type=submit]"}, {"wait": 800}]},
    {"slug": "login-rate-limited", "path": "/login", "category": "auth", "state": "rate-limited", "mock_sets": ["anonymous"],
     "mocks": st("login-rate-limited"),
     "actions": [{"fill": "#email", "value": "synthetic.user@example.test"}, {"fill": "#password", "value": "wrong-password"},
                 {"click": "button[type=submit]"}, {"wait": 800}]},
    {"slug": "signup", "path": "/signup", "category": "auth", "mock_sets": ["anonymous"]},
    {"slug": "signup-error", "path": "/signup", "category": "auth", "state": "email-taken", "mock_sets": ["anonymous"],
     "mocks": st("signup-email-taken"),
     "actions": [{"fill": "#email", "value": "synthetic.user@example.test"}, {"fill": "#password", "value": "correct-horse-battery"},
                 {"click": "button[type=submit]"}, {"wait": 800}]},
    {"slug": "verify-pending", "path": "/signup/verify-pending", "category": "auth", "auth": True, "mock_sets": ["unverified"]},
    {"slug": "verify-success", "path": "/verify?token=synthetic-token", "category": "auth", "state": "success",
     "mock_sets": ["anonymous"], "mocks": st("verify-success")},
    {"slug": "verify-failure", "path": "/verify?token=synthetic-token", "category": "auth", "state": "expired",
     "mock_sets": ["anonymous"], "mocks": st("verify-expired")},
    {"slug": "forgot-password", "path": "/forgot-password", "category": "auth", "mock_sets": ["anonymous"]},
    {"slug": "forgot-password-sent", "path": "/forgot-password", "category": "auth", "state": "submitted", "mock_sets": ["anonymous"],
     "mocks": {"POST /auth/forgot-password": {"status": 200, "json": {"message": "If an account exists for that email, a reset link has been sent."}}},
     "actions": [{"fill": "#email", "value": "synthetic.user@example.test"}, {"click": "button[type=submit]"}, {"wait": 800}]},
    {"slug": "reset-password", "path": "/reset-password?token=synthetic-token", "category": "auth", "mock_sets": ["anonymous"]},
    # ------------------------------------------------------------------ app
    {**VERIFIED, "slug": "dashboard", "path": "/dashboard"},
    {**VERIFIED, "slug": "dashboard-empty", "path": "/dashboard", "state": "empty", "mocks": EMPTY_JOBS},
    {**VERIFIED, "slug": "dashboard-unverified", "path": "/dashboard", "state": "unverified", "mock_sets": ["unverified"]},
    {**VERIFIED, "slug": "dashboard-error", "path": "/dashboard", "state": "error",
     "mocks": {"/usage": {"status": 500, "json": {"detail": "Internal Server Error"}}}},
    {**VERIFIED, "slug": "dashboard-loading", "path": "/dashboard", "state": "loading", "wait_until": "load",
     "mocks": {"/jobs": {"pending": True}, "/usage": {"pending": True}}},
    {**VERIFIED, "slug": "jobs", "path": "/jobs"},
    {**VERIFIED, "slug": "jobs-loading", "path": "/jobs", "state": "loading", "wait_until": "load", "mocks": {"/jobs": {"pending": True}}},
    {**VERIFIED, "slug": "jobs-error", "path": "/jobs", "state": "error",
     "mocks": {"/jobs": {"status": 500, "json": {"detail": "Internal Server Error"}}}},
    {**VERIFIED, "slug": "jobs-empty", "path": "/jobs", "state": "empty", "mocks": EMPTY_JOBS},
    {**VERIFIED, "slug": "jobs-long", "path": "/jobs", "state": "long-content",
     "mocks": {"/jobs": {"status": 200, "json": {"total": 45, "items": [
         dict(M["mock_sets"]["verified"]["/jobs"]["json"]["items"][i % 4], id=f"00000000-0000-4000-8000-{i:012d}",
              repo_url=f"https://github.com/some-organization-with-a-long-name/repository-number-{i}-with-a-long-name")
         for i in range(20)]}}}},
    {**VERIFIED, "slug": "jobs-new", "path": "/jobs/new"},
    {**VERIFIED, "slug": "jobs-new-capacity", "path": "/jobs/new", "state": "capacity-exhausted",
     "mocks": st("submit-capacity-exhausted"), "actions": SUBMIT},
    {**VERIFIED, "slug": "jobs-new-quota", "path": "/jobs/new", "state": "quota-exhausted",
     "mocks": st("submit-quota-exhausted", "usage-exhausted"), "actions": SUBMIT},
    {**VERIFIED, "slug": "jobs-new-invalid", "path": "/jobs/new", "state": "invalid-repository",
     "mocks": st("submit-invalid-repository"), "actions": SUBMIT},
    {**VERIFIED, "slug": "jobs-new-paused", "path": "/jobs/new", "state": "paused", "mocks": st("usage-paused")},
    {**VERIFIED, "slug": "job-submitted-queued", "path": f"/jobs/{JOB}?submitted=queued", "state": "submission-queued", "mocks": st("job-queued")},
    {**VERIFIED, "slug": "job-submitted-deferred", "path": f"/jobs/{JOB}?submitted=deferred", "state": "submission-deferred", "mocks": st("job-queued")},
    {**VERIFIED, "slug": "job-running", "path": f"/jobs/{JOB}", "state": "running", "mocks": st("job-running")},
    {**VERIFIED, "slug": "job-completed", "path": f"/jobs/{JOB}", "state": "completed"},
    {**VERIFIED, "slug": "job-detail-loading", "path": f"/jobs/{JOB}", "state": "loading", "wait_until": "load",
     "mocks": {"/jobs/*": {"pending": True}}},
    {**VERIFIED, "slug": "job-failed", "path": f"/jobs/{JOB}", "state": "failed-too-large", "mocks": st("job-failed-too-large")},
    {**VERIFIED, "slug": "job-failed-worker-lost", "path": f"/jobs/{JOB}", "state": "failed-worker-lost", "mocks": st("job-failed-worker-lost")},
    {**VERIFIED, "slug": "job-canceled", "path": f"/jobs/{JOB}", "state": "canceled", "mocks": st("job-canceled")},
    {**VERIFIED, "slug": "job-expired", "path": f"/jobs/{JOB}", "state": "artifacts-expired",
     "mocks": {"/jobs/*": {"status": 200, "json": job_json(artifacts_available=False)}}},
    {**VERIFIED, "slug": "job-download-expired", "path": f"/jobs/{JOB}", "state": "download-410",
     "mocks": st("artifacts-expired"), "actions": [{"click": "section[aria-labelledby=downloads-title] button"}, {"wait": 1000}]},
    {**VERIFIED, "slug": "job-slices-open", "path": f"/jobs/{JOB}", "state": "slice-outputs",
     "actions": [{"click": "section[aria-labelledby=slices-title] button[aria-expanded]"}, {"wait": 800}]},
    {**VERIFIED, "slug": "usage", "path": "/usage"},
    {**VERIFIED, "slug": "usage-exhausted", "path": "/usage", "state": "exhausted", "mocks": st("usage-exhausted")},
    {**VERIFIED, "slug": "slices", "path": "/slices"},
    {**VERIFIED, "slug": "slices-selected", "path": f"/slices?job={JOB}", "state": "source-selected"},
    {**VERIFIED, "slug": "slices-running", "path": f"/slices?job={JOB}", "state": "running",
     "mocks": slice_seq(dict(manifest, status="running", artifacts=[])), "actions": SLICE_GO},
    {**VERIFIED, "slug": "slices-completed", "path": f"/slices?job={JOB}", "state": "completed",
     "mocks": slice_seq(manifest), "actions": SLICE_GO},
    {**VERIFIED, "slug": "slices-failed", "path": f"/slices?job={JOB}", "state": "failed",
     "mocks": slice_seq(dict(manifest, status="failed", artifacts=[], error="The slicer failed.")), "actions": SLICE_GO},
    {**VERIFIED, "slug": "slices-quota", "path": f"/slices?job={JOB}", "state": "quota-exhausted",
     "mocks": st("slice-quota-exhausted"), "actions": SLICE_GO},
    {**VERIFIED, "slug": "account", "path": "/account"},
    {**VERIFIED, "slug": "account-unverified", "path": "/account", "state": "unverified", "mock_sets": ["unverified"]},
    {**VERIFIED, "slug": "account-user-menu", "path": "/account", "state": "user-menu-open",
     "actions": [{"click": "header button[aria-haspopup=menu]"}, {"wait": 300}]},
    {**VERIFIED, "slug": "app-menu-open", "path": "/dashboard", "state": "nav-drawer-open",
     "viewports": ["tablet", "mobile", "small-mobile"],
     "actions": [{"click": "button[aria-label='Open navigation menu']"}, {"wait": 400}]},
    {**VERIFIED, "slug": "faq-app", "path": "/FAQ"},
    {**VERIFIED, "slug": "legacy-tokens-auth", "path": "/tokens", "category": "redirect", "state": "retired-url"},
]

cfg = {
    "base_url": "http://pviz-fe:3000",
    "mock_host": "api.mock.test",
    "allow_hosts": ["pviz-fe"],
    "fixed_time": "2026-10-27T12:00:00Z",
    "synthetic_cookie": "synthetic-session-not-a-real-token",
    "mock_version": M["mock_version"],
    "note": "P6 page states (API v2). Generated by make_pages_p6.py from mocks.s2.json; pages.json (P1) is unchanged.",
    "mock_sets": copy.deepcopy(M["mock_sets"]),
    "pages": pages,
}
(HERE / "pages.p6.json").write_text(json.dumps(cfg, indent=1))
print(f"pages.p6.json: {len(pages)} page states")
