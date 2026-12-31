# SPDX-License-Identifier: AGPL-3.0-only
"""Broken-link check over links collected by capture.py (desktop pass).
usage: python crawl_links.py <findings.json> <base_url> <out.json>
Internal links (same host or relative) are fetched with GET (redirects followed);
external links are listed but not fetched (the harness runs offline)."""
import json, sys
from urllib.parse import urljoin, urlparse
from playwright.sync_api import sync_playwright

fnd = json.load(open(sys.argv[1])); base = sys.argv[2].rstrip("/"); host = urlparse(base).hostname
internal, external = {}, {}
for r in fnd["results"]:
    for href in r.get("links") or []:
        if href.startswith(("mailto:", "tel:", "javascript:")) or href.startswith("#"):
            continue
        url = urljoin(base + r["path"], href).split("#")[0]
        (internal if urlparse(url).hostname == host else external).setdefault(url, set()).add(r["slug"])
results = []
with sync_playwright() as p:
    req = p.request.new_context()
    for url in sorted(internal):
        try:
            resp = req.get(url, timeout=30000, max_redirects=5)
            results.append({"url": url.replace(base, ""), "status": resp.status, "final": resp.url.replace(base, ""), "linked_from": sorted(internal[url])[:5]})
        except Exception as e:
            results.append({"url": url.replace(base, ""), "status": None, "error": str(e).splitlines()[0][:200], "linked_from": sorted(internal[url])[:5]})
broken = [r for r in results if not r["status"] or r["status"] >= 400]
json.dump({"internal_checked": len(results), "broken": broken, "internal": results,
           "external_not_checked": {u: sorted(s)[:5] for u, s in sorted(external.items())}}, open(sys.argv[3], "w"), indent=2)
print(f"internal links checked={len(results)} broken={len(broken)} external(not checked)={len(external)}")
