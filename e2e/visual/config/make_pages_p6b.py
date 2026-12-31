#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Generate e2e/visual/config/pages.p6b.json - the P6b (PVIZ-RELAUNCH-009) page states.

Starts from pages.p6.json (the 74 P6 states, unchanged, for before/after continuity) and adds:
  * GET /auth/challenge in every mock set (Turnstile enforced, Cloudflare's public always-pass
    test site key), and a static stub for Cloudflare's widget script (static_routes): it draws a
    fixed-size box and reports a token at once, so the forms render as they do with the real
    widget and the captures are deterministic. No request leaves the harness network.
  * the new states: challenge refusals, sign-up velocity, the sign-in challenge, the feedback page
    (sent / unavailable / in the app), the in-app About page.
The P6 "signup-error" state (email_taken) no longer exists in the API: it now shows a refused
verification check.
usage: python3 make_pages_p6b.py   (writes pages.p6b.json next to this file)
"""
import copy
import json
from pathlib import Path

HERE = Path(__file__).parent
cfg = json.loads((HERE / "pages.p6.json").read_text())

CHALLENGE = {"status": 200, "json": {"provider": "turnstile", "enforced": True, "site_key": "1x00000000000000000000AA",
                                     "actions": {"signup": True, "password_reset": True, "feedback": True,
                                                 "login": "after_failures"}}}
for mock_set in cfg["mock_sets"].values():
    mock_set["/auth/challenge"] = CHALLENGE

STUB = r"""(function () {
  var n = 0, w = {};
  window.turnstile = {
    render: function (el, o) {
      var id = "stub-" + (++n), b = document.createElement("div");
      b.setAttribute("data-stub-turnstile", id);
      b.style.cssText = "display:flex;align-items:center;gap:10px;height:65px;padding:0 14px;border:1px solid #334155;border-radius:6px;background:#1e293b;color:#e2e8f0;font:14px system-ui,sans-serif";
      b.innerHTML = '<span style="display:inline-block;width:22px;height:22px;border-radius:4px;background:#059669"></span><span>Success!</span><span style="margin-left:auto;font-size:11px;color:#cbd5e1">Turnstile (stub)</span>';
      (typeof el === "string" ? document.querySelector(el) : el).appendChild(b);
      w[id] = o; setTimeout(function () { o.callback && o.callback("stub-token-" + id); }, 0);
      return id;
    },
    reset: function (id) { var o = w[id]; if (o) setTimeout(function () { o.callback && o.callback("stub-token-" + id + "-r"); }, 0); },
    remove: function (id) { delete w[id]; var e = document.querySelector('[data-stub-turnstile="' + id + '"]'); if (e) e.remove(); },
    getResponse: function () { return "stub-token"; }
  };
})();"""
cfg["static_routes"] = {"https://challenges.cloudflare.com/turnstile/v0/api.js": {"body": STUB, "content_type": "application/javascript"}}

VERIFIED = {"mock_sets": ["verified"], "auth": True, "category": "app"}
SIGNUP = [{"fill": "#email", "value": "synthetic.user@example.test"}, {"fill": "#password", "value": "correct-horse-battery"},
          {"wait_for": "text=Verification complete."}, {"click": "button[type=submit]"}, {"wait": 800}]
LOGIN = [{"fill": "#email", "value": "synthetic.user@example.test"}, {"fill": "#password", "value": "correct-horse-battery"},
         {"click": "button[type=submit]"}, {"wait": 800}]
FEEDBACK = [{"fill": "#fb-name", "value": "Synthetic Tester"}, {"fill": "#fb-email", "value": "synthetic.user@example.test"},
            {"fill": "#fb-subject", "value": "Bug report"},
            {"fill": "#fb-message", "value": "The slicer page showed an error for analysis 00000000-0000-4000-8000-0000000000a1."},
            {"wait_for": "text=Verification complete."}, {"click": "button[type=submit]"}, {"wait": 800}]


def err(status, code, detail, retry_after=None):
    body = {"detail": detail, "error": code, **({"retry_after": retry_after} if retry_after else {})}
    headers = {"X-PViz-Error": code, **({"Retry-After": str(retry_after)} if retry_after else {})}
    return {"status": status, "json": body, "headers": headers}


pages = cfg["pages"]
for p in pages:
    if p["slug"] == "signup-error":       # email_taken was removed from the API (no enumeration)
        p["state"] = "challenge-failed"
        p["mocks"] = {"POST /auth/signup": err(400, "challenge_failed",
                                               "The verification check did not succeed. Complete it again and resubmit.")}
        p["actions"] = SIGNUP

pages += [
    {"slug": "signup-velocity", "path": "/signup", "category": "auth", "state": "velocity-limited", "mock_sets": ["anonymous"],
     "mocks": {"POST /auth/signup": err(429, "signup_velocity_limited",
                                         "Too many accounts were created from your network today. Try again later.", 3600)},
     "actions": SIGNUP},
    {"slug": "signup-challenge-unavailable", "path": "/signup", "category": "auth", "state": "challenge-unavailable",
     "mock_sets": ["anonymous"],
     "mocks": {"POST /auth/signup": err(503, "challenge_unavailable",
                                         "The verification service is temporarily unavailable. Try again in a minute.", 30)},
     "actions": SIGNUP},
    {"slug": "login-challenge", "path": "/login", "category": "auth", "state": "challenge-required", "mock_sets": ["anonymous"],
     "mocks": {"POST /auth/login": err(400, "challenge_required", "Complete the verification check, then submit again.")},
     "actions": LOGIN + [{"wait_for": "text=Verification complete."}]},
    {"slug": "contact-sent", "path": "/publiccontact", "category": "public", "state": "sent", "mock_sets": ["anonymous"],
     "mocks": {"POST /api/contact": {"status": 200, "json": {"success": True, "message": "Thanks, your message was sent."}}},
     "actions": FEEDBACK},
    {"slug": "contact-unavailable", "path": "/publiccontact", "category": "public", "state": "unavailable",
     "mock_sets": ["anonymous"],
     "mocks": {"POST /api/contact": err(503, "feedback_unavailable",
                                         "The feedback form is not available right now. Email mikemc@pvizgenerator.com instead.", 3600)},
     "actions": FEEDBACK},
    {**VERIFIED, "slug": "contact-app", "path": "/contact"},
    {**VERIFIED, "slug": "about-app", "path": "/about"},
    # 2026-12-02: the bundle explorer (empty state; the bundle is chosen in the browser)
    {"slug": "explorer", "path": "/explorer", "category": "public", "mock_sets": ["anonymous"]},
]

cfg["note"] = ("P6b page states (API v2 + Turnstile). Generated by make_pages_p6b.py from pages.p6.json; "
               "pages.p6.json and pages.json are unchanged.")
(HERE / "pages.p6b.json").write_text(json.dumps(cfg, indent=1))
print(f"pages.p6b.json: {len(pages)} page states")
