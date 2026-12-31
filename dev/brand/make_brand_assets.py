# SPDX-License-Identifier: AGPL-3.0-only
"""Draw the PViz mark and write every logo file the frontend uses.

usage: python dev/brand/make_brand_assets.py [path to chrome]

The mark is the original PViz tree (a binary tree, root on top, coloured by depth from green through teal and cyan to
blue), redrawn as plain vector shapes on a dark tile. There are two masters because one drawing cannot do every size:
the full 4-level tree (8 leaves) is for 56 px and up; below that the leaves run together into a bar, so a reduced
3-level tree with heavier lines and bigger nodes takes over. (Decision and pixel proofs: 2026-12-15.)

Writes (relative to the repo root):
  frontend/public/brand/pviz-tile.svg, pviz-tile-small.svg   the tile, full and reduced
  frontend/public/brand/pviz-glyph-on-dark.svg, -on-light    the reduced mark without the tile (light uses deeper colours)
  frontend/public/favicon.ico                                16, 32 and 48 px, reduced master
  frontend/app/icon.svg                                      the favicon Next serves as <link rel="icon">
  frontend/app/apple-icon.png                                180 px, full master
  frontend/app/opengraph-image.png, twitter-image.png        1200 x 630 share image
  frontend/public/brand/share.png                            the same image at a stable URL (a page that sets its own
                                                             openGraph replaces the file-based one)
"""
import base64
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
FE = ROOT / "frontend"
DARK = ["#34d399", "#2dd4bf", "#22d3ee", "#60a5fa"]  # root, level 2, level 3, leaves
LIGHT = ["#059669", "#0d9488", "#0891b2", "#3b82f6"]  # deeper, for a light page


def edge(x1, y1, x2, y2, col, w, opacity):
    return (f'<path d="M{x1:.2f} {y1}L{x2:.2f} {y2}" stroke="{col}" stroke-opacity="{opacity}" '
            f'stroke-width="{w}" stroke-linecap="round"/>')


def full(c):
    xs = [3 + i * 3.714 for i in range(8)]
    l3 = [(xs[2 * i] + xs[2 * i + 1]) / 2 for i in range(4)]
    l2 = [(l3[0] + l3[1]) / 2, (l3[2] + l3[3]) / 2]
    y = [4.5, 12, 19.5, 27.5]
    s = ""
    for x in l2:
        s += edge(16, y[0], x, y[1], c[1], 1.3, ".6")
    for i, x in enumerate(l3):
        s += edge(l2[i // 2], y[1], x, y[2], c[2], 1.2, ".6")
    for i, x in enumerate(xs):
        s += edge(l3[i // 2], y[2], x, y[3], c[3], 1.1, ".6")
    s += f'<circle cx="16" cy="{y[0]}" r="3.1" fill="{c[0]}"/>'
    for x in l2:
        s += f'<circle cx="{x:.2f}" cy="{y[1]}" r="2.6" fill="{c[1]}"/>'
    for x in l3:
        s += f'<circle cx="{x:.2f}" cy="{y[2]}" r="2.2" fill="{c[2]}"/>'
    for x in xs:
        s += f'<circle cx="{x:.2f}" cy="{y[3]}" r="1.7" fill="{c[3]}"/>'
    return s


def small(c):
    s = ""
    for x in (8, 24):
        s += edge(16, 6, x, 16, c[1], 2.2, ".7")
    for x, p in ((4, 8), (12, 8), (20, 24), (28, 24)):
        s += edge(p, 16, x, 26, c[2], 2.2, ".7")
    s += f'<circle cx="16" cy="6" r="4.2" fill="{c[0]}"/>'
    for x in (8, 24):
        s += f'<circle cx="{x}" cy="16" r="3.6" fill="{c[1]}"/>'
    for x in (4, 12, 20, 28):
        s += f'<circle cx="{x}" cy="26" r="3.1" fill="{c[3]}"/>'
    return s


def tile(g, rx=7, border="#1e293b"):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">'
            f'<rect x=".5" y=".5" width="31" height="31" rx="{rx}" fill="#0b1220" stroke="{border}"/>'
            f'<g transform="translate(3.2 3.2) scale(0.8)">{g}</g></svg>\n')


def bare(g):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32">{g}</svg>\n'


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def screenshot(chrome: str, html: str, w: int, h: int, transparent: bool = False) -> Image.Image:
    with tempfile.TemporaryDirectory() as d:
        page, shot = Path(d) / "p.html", Path(d) / "p.png"
        page.write_text(html, encoding="utf-8")
        args = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={w},{h}",
                "--force-device-scale-factor=1", f"--screenshot={shot}", page.as_uri()]
        if transparent:
            args.insert(-1, "--default-background-color=00000000")
        subprocess.run(args, check=True, capture_output=True, timeout=120)
        return Image.open(shot).convert("RGBA").crop((0, 0, w, h))


def raster(chrome: str, svg_text: str, px: int) -> Image.Image:
    svg = svg_text.strip().replace('width="32" height="32"', f'width="{px}" height="{px}"', 1)
    return screenshot(chrome, f'<!doctype html><body style="margin:0;background:transparent">{svg}', px, px, transparent=True)


def share_html(logo_png_b64: str) -> str:
    return f"""<!doctype html><meta charset="utf-8">
<body style="margin:0;width:1200px;height:630px;color:#f8fafc;box-sizing:border-box;padding:0 90px;display:flex;align-items:center;gap:64px;
font-family:'Segoe UI','Geist',system-ui,Arial,sans-serif;
background:radial-gradient(1000px 520px at 85% 10%,#0f2a2a 0%,#020617 60%)">
<img src="data:image/png;base64,{logo_png_b64}" width="220" height="220" style="flex:none;border-radius:44px">
<div>
<div style="font-size:30px;color:#34d399;font-weight:600;letter-spacing:.02em;margin-bottom:18px">PViz</div>
<div style="font-size:66px;line-height:1.08;font-weight:700;max-width:760px">Give your AI the structure of your codebase</div>
<div style="font-size:28px;color:#94a3b8;margin-top:26px;max-width:760px;line-height:1.35">Dependencies, import cycles and calls of any GitHub repository, as a bundle and small slices.</div>
<div style="font-size:24px;color:#64748b;margin-top:34px">pvizgenerator.com</div>
</div>"""


def main():
    chrome = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("CHROME")) or "C:/Program Files/Google/Chrome/Application/chrome.exe"
    t_full, t_small = tile(full(DARK)), tile(small(DARK))
    write(FE / "public/brand/pviz-tile.svg", t_full)
    write(FE / "public/brand/pviz-tile-small.svg", t_small)
    write(FE / "public/brand/pviz-glyph-on-dark.svg", bare(small(DARK)))
    write(FE / "public/brand/pviz-glyph-on-light.svg", bare(small(LIGHT)))
    write(FE / "app/icon.svg", t_small)
    frames = [raster(chrome, t_small, s) for s in (16, 32, 48)]
    frames[2].save(FE / "public/favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48)], append_images=frames[:2])
    apple = tile(full(DARK), rx=0, border="#0b1220")
    raster(chrome, apple, 180).convert("RGB").save(FE / "app/apple-icon.png", optimize=True)
    buf = io.BytesIO()
    raster(chrome, t_full, 220).save(buf, "PNG")
    og = screenshot(chrome, share_html(base64.b64encode(buf.getvalue()).decode()), 1200, 630).convert("RGB")
    og.save(FE / "app/opengraph-image.png", optimize=True)
    og.save(FE / "app/twitter-image.png", optimize=True)
    og.save(FE / "public/brand/share.png", optimize=True)  # a stable URL for pages that set their own openGraph
    for p in ["public/brand/pviz-tile.svg", "public/brand/pviz-tile-small.svg", "public/brand/pviz-glyph-on-dark.svg",
              "public/brand/pviz-glyph-on-light.svg", "public/favicon.ico", "app/icon.svg", "app/apple-icon.png",
              "app/opengraph-image.png", "app/twitter-image.png", "public/brand/share.png"]:
        print(f"{(FE / p).stat().st_size:>8}  frontend/{p}")


if __name__ == "__main__":
    main()
