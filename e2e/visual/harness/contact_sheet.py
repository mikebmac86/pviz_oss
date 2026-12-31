# SPDX-License-Identifier: AGPL-3.0-only
"""Contact sheet: top crop of each capture, scaled, in a labelled grid. usage: contact_sheet.py <capture_dir> <viewport> <out.png> [crop_px] [thumb_w]"""
import sys; from pathlib import Path; from PIL import Image, ImageDraw
d, vp, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3]; crop = int(sys.argv[4]) if len(sys.argv) > 4 else 1800; tw = int(sys.argv[5]) if len(sys.argv) > 5 else 300
files = sorted((d / vp).glob("*.png")); cols = 6 if tw <= 300 else 4
thumbs = []
for f in files:
    im = Image.open(f).convert("RGB"); im = im.crop((0, 0, im.width, min(im.height, crop)))
    th = im.resize((tw, int(im.height * tw / im.width))); thumbs.append((f.stem, th))
rh = max(t.height for _, t in thumbs) + 22; rows = (len(thumbs) + cols - 1) // cols
sheet = Image.new("RGB", (cols * (tw + 10) + 10, rows * rh + 10), (255, 255, 255)); dr = ImageDraw.Draw(sheet)
for i, (name, t) in enumerate(thumbs):
    x, y = 10 + (i % cols) * (tw + 10), 10 + (i // cols) * rh
    dr.text((x, y), name, fill=(0, 0, 0)); sheet.paste(t, (x, y + 16))
sheet.save(out); print(out, sheet.size)
