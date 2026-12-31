# Visual regression harness

This captures the frontend in a browser. It is **isolated**: the frontend container runs on an `--internal` Docker network, and every API call is answered by versioned mocks inside the browser. Nothing reaches production or the internet. Output goes **outside** the repository; screenshots are never committed.

```bash
# 1. Build the frontend image with the mock API host baked in (no other change):
git archive HEAD:frontend | docker build --build-arg NEXT_PUBLIC_API_BASE_URL=http://api.mock.test -t pviz-vis/frontend:<rev> -
# 2. Capture all page-states × all viewports, run the link check, write the reports and contact sheets:
e2e/visual/run_visual.sh pviz-vis/frontend:<rev> <OUT>
#    (optional) --only slug1,slug2  --viewports-only desktop,mobile  --browser firefox
# 3. Technical gate. It fails only on technical problems NOT in config/known_issues.json:
docker run --rm -v "$PWD/e2e/visual:/h:ro" -v <out>:/o pviz-tools/playwright:1.48.0 python /h/harness/technical_gate.py /o /h/config/known_issues.json
# 4. Before/after pixel diff plus a report:
docker run --rm --user $(id -u):$(id -g) -v <root>:/r pviz-tools/playwright:1.48.0 python /h/harness/compare.py /r/before /r/after /r/diff
```

| File | Purpose |
|---|---|
| `config/viewports.json` | desktop 1440×900, medium-desktop 1024×768, tablet 768×1024, mobile 390×844, small-mobile 360×740 |
| `config/pages.json` | 52 page-states (public, error, auth, app; empty, loading, error, completed, long-content, menu-open), the mock sets, a pinned clock (2026-10-27T12:00Z), UTC, en-US. `mock_version` names the API shape version. |
| `config/known_issues.json` | Technical issues present in the P1 baseline. These are existing defects, **not approvals**. Remove an entry when it is fixed. |
| `harness/capture.py` | Full-page PNGs plus `findings.json`: console, page and hydration errors (including minified React codes), HTTP ≥ 400, missing same-origin assets, broken images, horizontal overflow and unclipped elements, layout shift, fonts, links |
| `harness/crawl_links.py` | Internal broken-link check. External links are listed but not fetched (the harness is offline). |
| `harness/summarize.py` | `AUTOMATED_CHECKS.md` table |
| `harness/technical_gate.py` | New-technical-issue gate (CI) |
| `harness/compare.py`, `harness/contact_sheet.py` | Pixel diffs; thumbnail grids for review |
| `Dockerfile.playwright` | Tool image: the official Playwright 1.48.0 base, pinned by digest, plus the `playwright` and `pillow` Python packages |

**Determinism.** The harness fixes the clock, timezone, locale, reduced motion, colour scheme and device scale factor, and injects CSS that freezes animations and transitions. Fonts are served by the frontend itself: `next/font` self-hosts them at build time. Polling pages are captured after a fixed settle time, using terminal-state mocks wherever possible.

See `BASELINE_POLICY.md` for how captures are classified and approved.

## Before / after page sets kept from the relaunch

### Verified-account contract (P2a)

`config/pages.p2a-before.json` and `config/pages.p2a-after.json` hold the same 10 page-states with the
API responses before and after P2a (unverified users get 403 `email_unverified`; unsafe repository input
gets 400; `/auth/me` reports `is_verified`). Frontend code did not change in P2a; these states show how
the unchanged frontend renders the changed API. Run each with `PVIZ_VIS_PAGES=<abs path> run_visual.sh
<FRONTEND_IMAGE> <OUT>` and compare with `harness/compare.py`.

### Slices page, one engine (P3)

`config/pages.p3-before.json` / `pages.p3-after.json`: six `/slices` states rendered with the
dual-engine capabilities response (18 available, 7 unavailable) and the single-engine one (all 25).
They use two harness actions added in P3: `{"upload": <file input>, "name": ..., "json": {...}}`
(sets the bundle file) and `{"select": <select>, "value": ...}` (chooses a slice mode).

## Repeatable site checks (`checks/`)

Plain Node scripts that drive a local Chrome through the DevTools protocol against a running site (`SITE=https://host`,
`CHROME=/path/to/chrome`, `OUT=dir`, `SCHEME=light|dark` for the system colour scheme, default light; the defaults are the production site and a Windows Chrome path). They read public
pages and change nothing.

| Script | What it checks |
|---|---|
| `checks/sweep.mjs` | Horizontal overflow, clipped text and broken images at 320, 768, 1024 and 1920 px, console and network errors, and transfer size, for the public pages and every demo page |
| `checks/focus.mjs` | Keyboard focus: a visible focus indicator on every Tab stop, whether a skip link exists, and the primary button's hover state |
| `checks/audit.mjs` | Text contrast (WCAG AA, against the nearest opaque background), heading and image-alt structure, `lang`, description, canonical and share-image tags |

Run them before and after a UI change, in each theme, next to the pixel diff above.
