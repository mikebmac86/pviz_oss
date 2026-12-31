# SPDX-License-Identifier: AGPL-3.0-only
"""Pixel comparison of two capture sets (same <viewport>/<slug>.png layout).
usage: python compare.py <before_dir> <after_dir> <diff_out_dir>
Writes diff PNGs (changed pixels in red over a dimmed 'after') and compare.json / compare.md.
Metrics are triage aids only; human review of every flagged page is required."""
import json, sys
from pathlib import Path
from PIL import Image, ImageChops

def pad(im, w, h):
    c = Image.new("RGB", (w, h), (255, 0, 255)); c.paste(im, (0, 0)); return c

def main(a, b, o):
    a, b, o = Path(a), Path(b), Path(o); rows = []
    for fa in sorted(a.glob("*/*.png")):
        rel = fa.relative_to(a); fb = b / rel
        if not fb.exists(): rows.append({"page": str(rel), "status": "missing_after"}); continue
        ia, ib = Image.open(fa).convert("RGB"), Image.open(fb).convert("RGB")
        w, h = max(ia.width, ib.width), max(ia.height, ib.height)
        pa, pb = pad(ia, w, h), pad(ib, w, h)
        d = ImageChops.difference(pa, pb).convert("L").point(lambda v: 255 if v > 24 else 0)
        changed = sum(d.histogram()[255:]) / (w * h)
        out = Image.blend(pb, Image.new("RGB", (w, h), (0, 0, 0)), 0.6); out.paste((255, 0, 0), mask=d)
        (o / rel.parent).mkdir(parents=True, exist_ok=True); out.save(o / rel)
        rows.append({"page": str(rel), "status": "compared", "before_size": [ia.width, ia.height], "after_size": [ib.width, ib.height],
                     "height_delta_px": ib.height - ia.height, "changed_pixel_ratio": round(changed, 4), "diff": str(rel)})
    for fb in sorted(b.glob("*/*.png")):
        if not (a / fb.relative_to(b)).exists(): rows.append({"page": str(fb.relative_to(b)), "status": "new_in_after"})
    o.mkdir(parents=True, exist_ok=True); json.dump(rows, open(o / "compare.json", "w"), indent=2)
    with open(o / "compare.md", "w") as f:
        f.write(f"# Visual comparison\n\nbefore: `{a}`\n\nafter: `{b}`\n\n| page | status | height Δ px | changed pixels |\n|---|---|---|---|\n")
        for r in rows: f.write(f"| {r['page']} | {r['status']} | {r.get('height_delta_px','')} | {r.get('changed_pixel_ratio','')} |\n")

if __name__ == "__main__":
    main(*sys.argv[1:4])
