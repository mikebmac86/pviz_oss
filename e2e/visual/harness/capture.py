# SPDX-License-Identifier: AGPL-3.0-only
"""PViz visual capture harness.

usage: python capture.py <pages.json> <viewports.json> <out_dir> [--only slug,slug] [--viewports a,b]

Navigates (GET only) a frontend under test, applies versioned API mocks in the browser
(page.route; nothing reaches a real backend), optionally performs scripted interactions,
and records per page/state/viewport: a full-page PNG plus findings (console errors, page
errors, hydration errors, HTTP >= 400, missing same-origin assets, broken images,
horizontal overflow and unclipped overflowing elements, layout shift, fonts, links).
"""
from __future__ import annotations

import os
import argparse
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

FREEZE_CSS = ("*,*::before,*::after{animation-duration:0s!important;animation-delay:0s!important;"
              "transition:none!important;caret-color:transparent!important;scroll-behavior:auto!important}")
HYDRATION = re.compile(r"hydrat|Minified React error #(418|419|421|422|423|425)", re.I)
CLS_INIT = """(() => { window.__pvizCls = 0; try { new PerformanceObserver(l => { for (const e of l.getEntries())
  if (!e.hadRecentInput) window.__pvizCls += e.value; }).observe({type: 'layout-shift', buffered: true}); } catch (e) {} })()"""
PROBE = """() => {
  const vw = window.innerWidth, de = document.documentElement;
  const out = {scrollWidth: de.scrollWidth, innerWidth: vw, scrollHeight: de.scrollHeight, title: document.title,
               cls: Math.round((window.__pvizCls || 0) * 10000) / 10000};
  out.horizontal_overflow = out.scrollWidth > vw + 1;
  out.broken_images = [...document.images].filter(i => i.complete && i.naturalWidth === 0).map(i => i.currentSrc || i.src).slice(0, 20);
  const offenders = [];
  for (const el of document.querySelectorAll('body *')) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && r.right > vw + 1) {
      let p = el.parentElement, clipped = false;
      while (p) { const s = getComputedStyle(p); if (/(auto|scroll|hidden|clip)/.test(s.overflowX)) { clipped = true; break; } p = p.parentElement; }
      if (!clipped) offenders.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
        (typeof el.className === 'string' && el.className.trim() ? '.' + el.className.trim().split(/\\s+/).slice(0, 3).join('.') : '') + ' right=' + Math.round(r.right));
    }
  }
  out.unclipped_overflow_count = offenders.length; out.unclipped_overflow_elements = offenders.slice(0, 10);
  const cs = getComputedStyle(document.body);
  out.font = {body_family: cs.fontFamily, fonts_status: document.fonts ? document.fonts.status : null,
              loaded_faces: document.fonts ? [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family).filter((v, i, a) => a.indexOf(v) === i) : []};
  out.links = [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href')).filter((v, i, a) => a.indexOf(v) === i).slice(0, 400);
  return out;
}"""


def resolve_mocks(cfg: dict, page: dict) -> dict:
    mocks = {}
    for name in page.get("mock_sets", []):
        mocks.update(cfg["mock_sets"][name])
    mocks.update(page.get("mocks", {}))
    return mocks


def match_mock(mocks: dict, method: str, path: str):
    for key in (f"{method} {path}", path):
        if key in mocks:
            return mocks[key]
    for key, val in mocks.items():
        m, _, p = key.partition(" ") if " " in key else ("", "", key)
        if (not m or m == method) and "*" in p and re.fullmatch(re.escape(p).replace(r"\*", "[^/]+"), path):
            return val
    return None


def run_actions(page, actions, rec):
    for a in actions or []:
        try:
            if "fill" in a:
                page.fill(a["fill"], a["value"], timeout=5000)
            elif "click" in a:
                page.click(a["click"], timeout=5000)
            elif "wait" in a:
                page.wait_for_timeout(a["wait"])
            elif "wait_for" in a:
                page.wait_for_selector(a["wait_for"], timeout=8000)
            elif "select" in a:   # {"select": <select selector>, "value": <option value>} (P3)
                page.select_option(a["select"], a["value"], timeout=5000)
            elif "upload" in a:   # {"upload": <file input selector>, "name": "x.json", "json": {...}} (P3)
                page.set_input_files(a["upload"], files=[{"name": a.get("name", "upload.json"),
                                                          "mimeType": "application/json",
                                                          "buffer": json.dumps(a.get("json", {})).encode()}],
                                     timeout=5000)
        except Exception as e:  # recorded, never fatal
            rec["action_errors"].append(f"{a}: {str(e).splitlines()[0][:200]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pages"); ap.add_argument("viewports"); ap.add_argument("out")
    ap.add_argument("--only", default=""); ap.add_argument("--viewports-only", default="")
    ap.add_argument("--browser", default="chromium")
    ap.add_argument("--axe", default="", help="axe-core script: also run an accessibility scan per state (P6)")
    args = ap.parse_args()
    axe_src = Path(args.axe).read_text() if args.axe else None
    cfg = json.loads(Path(args.pages).read_text()); vps = json.loads(Path(args.viewports).read_text())
    only = set(filter(None, args.only.split(","))); vonly = set(filter(None, args.viewports_only.split(",")))
    base = cfg["base_url"].rstrip("/"); base_host = urlparse(base).hostname
    mock_host = cfg.get("mock_host"); allow = set(cfg.get("allow_hosts") or []) | {base_host}
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    fixed = datetime.fromisoformat(cfg["fixed_time"].replace("Z", "+00:00")) if cfg.get("fixed_time") else None
    results = []
    with sync_playwright() as p:
        browser = getattr(p, args.browser).launch()
        for vname, vp in vps.items():
            if vonly and vname not in vonly:
                continue
            (out / vname).mkdir(exist_ok=True)
            for pg in cfg["pages"]:
                if only and pg["slug"] not in only:
                    continue
                if pg.get("viewports") and vname not in pg["viewports"]:  # P6: viewport-specific states
                    continue
                ctx = browser.new_context(viewport={"width": vp[0], "height": vp[1]}, locale="en-US", timezone_id="UTC",
                                          device_scale_factor=1, reduced_motion="reduce", color_scheme=os.environ.get("PVIZ_VIS_SCHEME", "dark"))
                if pg.get("auth"):
                    ctx.add_cookies([{"name": "pviz_auth", "value": cfg["synthetic_cookie"], "url": base}])
                mocks = json.loads(json.dumps(resolve_mocks(cfg, pg)))  # private copy (sequence counters)
                rec = {"viewport": vname, "slug": pg["slug"], "path": pg["path"], "category": pg.get("category"),
                       "state": pg.get("state", "default"), "console_errors": [], "page_errors": [], "http_errors": [],
                       "missing_assets": [], "unmocked_api": [], "action_errors": []}

                def route(r, _request=None, *, rec=rec, mocks=mocks):  # keyword-only: Playwright passes (route, request)
                    u = urlparse(r.request.url)
                    static = (cfg.get("static_routes") or {}).get(f"{u.scheme}://{u.netloc}{u.path}")
                    if static:  # P6b: a third-party script replaced by a local stub (e.g. the Turnstile widget)
                        return r.fulfill(status=200, body=static["body"], headers={"Content-Type": static["content_type"]})
                    if mock_host and u.hostname == mock_host:
                        m = match_mock(mocks, r.request.method, u.path.rstrip("/") or "/")
                        if m is None:
                            rec["unmocked_api"].append(f"{r.request.method} {u.path}")
                            return r.fulfill(status=404, json={"detail": "not mocked"})
                        if m.get("pending"):
                            return None  # never answered: loading state
                        if "sequence" in m:  # P6: successive answers (submit, then polling), last one repeats
                            seq = m["sequence"]
                            i = m.setdefault("_i", 0)
                            m["_i"] = min(i + 1, len(seq) - 1)
                            m = seq[i]
                        return r.fulfill(status=m.get("status", 200), json=m.get("json"), headers=m.get("headers"))
                    if u.hostname not in allow:
                        return r.abort()
                    return r.continue_()
                ctx.route("**/*", route)
                page = ctx.new_page()
                if fixed:
                    page.clock.set_fixed_time(fixed)
                page.add_init_script(CLS_INIT)
                page.on("console", lambda m, rec=rec: rec["console_errors"].append(m.text[:300]) if m.type == "error" else None)
                page.on("pageerror", lambda e, rec=rec: rec["page_errors"].append(str(e)[:300]))

                def on_resp(r, rec=rec):
                    if r.status >= 400:
                        rec["http_errors"].append(f"{r.status} {r.url[:200]}")
                        if urlparse(r.url).hostname == base_host and r.request.resource_type in ("image", "stylesheet", "script", "font", "media"):
                            rec["missing_assets"].append(f"{r.status} {r.url[:200]}")
                page.on("response", on_resp)
                t = time.time()
                try:
                    resp = page.goto(base + pg["path"], wait_until=pg.get("wait_until", "networkidle"), timeout=45000)
                    rec["status"] = resp.status if resp else None
                except Exception as e:
                    rec["nav_error"] = str(e).splitlines()[0][:300]
                try:
                    page.add_style_tag(content=FREEZE_CSS)
                except Exception:
                    pass
                run_actions(page, pg.get("actions"), rec)
                page.wait_for_timeout(pg.get("settle_ms", 1200))
                try:
                    page.evaluate("document.fonts && document.fonts.ready")
                except Exception:
                    pass
                rec["final_url"] = page.url.replace(base, "")
                if axe_src:  # WCAG 2.x A/AA rules; violations recorded, never fatal here
                    try:
                        page.add_script_tag(content=axe_src)
                        res = page.evaluate("""async () => { const r = await axe.run(document, {runOnly: {type: 'tag',
                            values: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}, resultTypes: ['violations']});
                            return r.violations.map(v => ({id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length,
                              targets: v.nodes.slice(0, 5).map(n => n.target.join(' '))})); }""")
                        rec["axe_violations"] = res
                    except Exception as e:
                        rec["axe_error"] = str(e)[:200]
                try:
                    rec.update(page.evaluate(PROBE))
                except Exception as e:
                    rec["probe_error"] = str(e)[:200]
                rec["hydration_errors"] = [m for m in rec["console_errors"] + rec["page_errors"] if HYDRATION.search(m)]
                shot = out / vname / f"{pg['slug']}.png"
                try:
                    page.screenshot(path=str(shot), full_page=True, animations="disabled")
                    rec["screenshot"] = str(shot.relative_to(out))
                except Exception as e:
                    rec["screenshot_error"] = str(e)[:200]
                rec["seconds"] = round(time.time() - t, 1)
                if vname != "desktop":
                    rec.pop("links", None)
                results.append(rec)
                print(f"{vname:14s} {pg['slug']:28s} status={rec.get('status')} overflow={rec.get('horizontal_overflow')} "
                      f"cerr={len(rec['console_errors'])} perr={len(rec['page_errors'])} hyd={len(rec['hydration_errors'])} "
                      f"act_err={len(rec['action_errors'])} unmocked={len(rec['unmocked_api'])} -> {rec.get('final_url', '')[:60]}", flush=True)
                ctx.close()
        browser.close()
    (out / "findings.json").write_text(json.dumps({
        "base_url": base, "captured_at": datetime.now(timezone.utc).isoformat(), "browser": args.browser,
        "fixed_time": cfg.get("fixed_time"), "results": results}, indent=2))


if __name__ == "__main__":
    main()
