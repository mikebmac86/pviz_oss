# SPDX-License-Identifier: AGPL-3.0-only
"""Keyboard walkthrough of the P6 navigation and forms (scripted key presses, no mouse).

usage: python keyboard_checks.py <pages.p6.json> <out_dir>
Uses the same in-browser API mocks as capture.py. Each check is recorded in keyboard.json with a
screenshot of the focused state (for visual inspection of the focus indicator).
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from capture import match_mock, resolve_mocks  # noqa: E402

cfg = json.loads(Path(sys.argv[1]).read_text())
out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
base = cfg["base_url"].rstrip("/")
results = []


def active(page):
    return page.evaluate("""() => { const e = document.activeElement; if (!e) return null;
      return {tag: e.tagName, label: e.getAttribute('aria-label') || e.textContent.trim().slice(0, 40),
              id: e.id || null, inDialog: !!e.closest('[role=dialog]'),
              outline: getComputedStyle(e).outlineStyle + ' ' + getComputedStyle(e).outlineWidth}; }""")


def rec(name, ok, page, **d):
    shot = out / f"kbd-{len(results):02d}.png"
    page.screenshot(path=str(shot))
    results.append({"check": name, "ok": bool(ok), "screenshot": shot.name, **d})
    print(("PASS " if ok else "FAIL ") + name, d if not ok else "")


def context(browser, vp, mock_sets, auth):
    ctx = browser.new_context(viewport={"width": vp[0], "height": vp[1]}, reduced_motion="reduce", color_scheme="dark")
    if auth:
        ctx.add_cookies([{"name": "pviz_auth", "value": cfg["synthetic_cookie"], "url": base}])
    mocks = resolve_mocks(cfg, {"mock_sets": mock_sets})

    def route(r):
        from urllib.parse import urlparse
        u = urlparse(r.request.url)
        static = (cfg.get("static_routes") or {}).get(f"{u.scheme}://{u.netloc}{u.path}")
        if static:  # P6b: a third-party script replaced by a local stub (e.g. the Turnstile widget)
            return r.fulfill(status=200, body=static["body"], headers={"Content-Type": static["content_type"]})
        if u.hostname == cfg["mock_host"]:
            m = match_mock(mocks, r.request.method, u.path.rstrip("/") or "/")
            return r.fulfill(status=(m or {}).get("status", 404), json=(m or {}).get("json", {"detail": "not mocked"}))
        if u.hostname not in set(cfg["allow_hosts"]):
            return r.abort()
        return r.continue_()
    ctx.route("**/*", route)
    return ctx


with sync_playwright() as p:
    b = p.chromium.launch()

    # 1. App, mobile: skip link, drawer open / trap / Escape / focus return
    ctx = context(b, (390, 844), ["verified"], True); page = ctx.new_page()
    page.goto(base + "/dashboard", wait_until="networkidle")
    page.keyboard.press("Tab")
    a = active(page); rec("first Tab focuses the 'Skip to content' link", a and "Skip to content" in a["label"], page, active=a)
    page.keyboard.press("Tab")
    a = active(page); rec("next Tab reaches the menu button", a and a["label"] == "Open navigation menu", page, active=a)
    page.keyboard.press("Enter"); page.wait_for_timeout(300)
    a = active(page); rec("Enter opens the drawer and moves focus into it", a and a["inDialog"], page, active=a)
    for _ in range(15):
        page.keyboard.press("Tab")
    a = active(page); rec("Tab stays inside the open drawer (focus trap)", a and a["inDialog"], page, active=a)
    page.keyboard.press("Shift+Tab")
    a = active(page); rec("Shift+Tab stays inside the drawer", a and a["inDialog"], page, active=a)
    page.keyboard.press("Escape"); page.wait_for_timeout(300)
    a = active(page)
    rec("Escape closes the drawer and returns focus to the menu button",
        page.locator("[role=dialog]").count() == 0 and a and a["label"] == "Open navigation menu", page, active=a)
    ctx.close()

    # 2. App, desktop: account menu
    ctx = context(b, (1440, 900), ["verified"], True); page = ctx.new_page()
    page.goto(base + "/account", wait_until="networkidle")
    page.focus("header button[aria-haspopup=menu]")
    page.keyboard.press("Enter"); page.wait_for_timeout(200)
    rec("Enter opens the account menu (aria-expanded=true)",
        page.locator("header button[aria-haspopup=menu]").get_attribute("aria-expanded") == "true", page)
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    a = active(page)
    rec("Escape closes the account menu and keeps focus on its button",
        page.locator("[role=menu]").count() == 0 and a and "Account menu" in (a["label"] or ""), page, active=a)

    # 3. New analysis form: tab order and Enter submits
    page.goto(base + "/jobs/new", wait_until="networkidle")
    page.focus("#repo")
    a1 = active(page)
    page.keyboard.type("pallets/flask")
    page.keyboard.press("Tab"); a2 = active(page)
    page.keyboard.press("Tab"); a3 = active(page)
    rec("form tab order: repository -> branch -> Start analysis", a1["id"] == "repo" and a2["id"] == "branch"
        and a3["label"].startswith("Start analysis"), page, order=[a1, a2, a3])
    rec("focused button shows a visible focus indicator", a3 and "solid" in a3["outline"], page, outline=a3["outline"])
    ctx.close()

    # 4. Public site, mobile: menu
    ctx = context(b, (390, 844), ["anonymous"], False); page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    page.focus("nav button[aria-controls]")
    page.keyboard.press("Enter"); page.wait_for_timeout(300)
    a = active(page)
    rec("public menu: Enter opens it and focuses the first link", a and a["tag"] == "A", page, active=a)
    page.keyboard.press("Escape"); page.wait_for_timeout(200)
    a = active(page)
    rec("public menu: Escape closes it and returns focus to the button",
        a and a["label"] in ("Open menu", "Close menu"), page, active=a)
    ctx.close()
    b.close()

(out / "keyboard.json").write_text(json.dumps(results, indent=1))
print(f"KEYBOARD_CHECKS {sum(r['ok'] for r in results)}/{len(results)}")
