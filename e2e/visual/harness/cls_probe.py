# SPDX-License-Identifier: AGPL-3.0-only
"""Layout-shift sources for selected page states (diagnostic; same in-browser mocks as capture.py).

usage: python cls_probe.py <pages.json> <viewports.json> <out.json> slug@viewport [slug@viewport ...]
Records every layout-shift entry with its value, time and the shifted nodes (selector, before/after rects).
"""
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
from capture import FREEZE_CSS, match_mock, resolve_mocks  # noqa: E402

cfg = json.loads(Path(sys.argv[1]).read_text())
vps = json.loads(Path(sys.argv[2]).read_text())
pages = {p["slug"]: p for p in cfg["pages"]}
base = cfg["base_url"].rstrip("/")
INIT = """(() => { window.__shifts = []; new PerformanceObserver(l => { for (const e of l.getEntries()) {
  if (e.hadRecentInput) continue;
  window.__shifts.push({value: Math.round(e.value * 1000) / 1000, t: Math.round(e.startTime),
    sources: (e.sources || []).map(s => { const n = s.node; let d = '?';
      if (n && n.nodeType === 1) d = n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') +
        (typeof n.className === 'string' && n.className.trim() ? '.' + n.className.trim().split(/\\s+/).slice(0, 4).join('.') : '') +
        ' "' + (n.textContent || '').trim().slice(0, 40) + '"';
      else if (n) d = '#text "' + (n.textContent || '').trim().slice(0, 40) + '"';
      const r = x => [Math.round(x.x), Math.round(x.y), Math.round(x.width), Math.round(x.height)];
      return {node: d, from: r(s.previousRect), to: r(s.currentRect)}; })}); } })
  .observe({type: 'layout-shift', buffered: true}); })()"""
out = {}
with sync_playwright() as p:
    b = p.chromium.launch()
    for spec in sys.argv[4:]:
        slug, vpn = spec.split("@")
        pg, (w, h) = pages[slug], vps[vpn]
        ctx = b.new_context(viewport={"width": w, "height": h}, reduced_motion="reduce", color_scheme="dark")
        if pg.get("auth"):
            ctx.add_cookies([{"name": "pviz_auth", "value": cfg["synthetic_cookie"], "url": base}])
        mocks = resolve_mocks(cfg, pg)

        def route(r):
            u = urlparse(r.request.url)
            static = (cfg.get("static_routes") or {}).get(f"{u.scheme}://{u.netloc}{u.path}")
            if static:  # P6b: a third-party script replaced by a local stub (e.g. the Turnstile widget)
                return r.fulfill(status=200, body=static["body"], headers={"Content-Type": static["content_type"]})
            if u.hostname == cfg["mock_host"]:
                m = match_mock(mocks, r.request.method, u.path.rstrip("/") or "/") or {}
                if "sequence" in m:
                    m = m["sequence"][-1]
                return r.fulfill(status=m.get("status", 404), json=m.get("json", {"detail": "not mocked"}))
            if u.hostname not in set(cfg["allow_hosts"]):
                return r.abort()
            return r.continue_()
        ctx.route("**/*", route)  # closes over this iteration's mocks; used before the next loop
        page = ctx.new_page()
        page.add_init_script(INIT)
        page.goto(base + pg["path"], wait_until="networkidle")
        page.add_style_tag(content=FREEZE_CSS)
        page.wait_for_timeout(800)
        shifts = page.evaluate("window.__shifts")
        out[spec] = {"total": round(sum(s["value"] for s in shifts), 3), "shifts": shifts}
        print(spec, out[spec]["total"])
        for s in shifts:
            print("  ", s["value"], s["t"], [x["node"] + f" {x['from']}->{x['to']}" for x in s["sources"]])
        ctx.close()
    b.close()
Path(sys.argv[3]).write_text(json.dumps(out, indent=1))
