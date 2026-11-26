#!/usr/bin/env python3
"""Make the Quorate Field wallpapers: a survey grid with topographic contours, no text, no insignia.

Writes PNG (shipped) for 3840x2160, 2560x1600 and 1920x1080, dark (images_dark/) and light
(images/), into src/desktop/dod/plasma/wallpapers/QuorateField/contents/. Needs numpy and rsvg-convert (development
machine only; the RPM ships the PNGs). The field is seeded, so a re-run gives the same pictures.

    python3 src/desktop/dod/tools/make_wallpapers.py
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DOD = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(DOD)))
OUT = os.path.join(DOD, "plasma", "wallpapers", "QuorateField", "contents")
SIZES = [(3840, 2160), (2560, 1600), (1920, 1080)]

TOKENS = json.load(open(os.path.join(REPO, "src", "brand", "tokens.json"), encoding="utf-8"))["themes"]
DARK, LIGHT = TOKENS["dod-dark"], TOKENS["dod-light"]
PALETTES = {
    "dark": {"top": "#101417", "bottom": DARK["bg"], "glow": "#1B2630", "line": "#8FA3B8", "index": DARK["accent_2"],
             "grid_minor": 0.050, "grid_major": 0.090, "contour": 0.15, "contour_index": 0.32, "tick": 0.24},
    "light": {"top": LIGHT["bg"], "bottom": "#E7EAED", "glow": "#FFFFFF", "line": "#5E7286", "index": LIGHT["accent_2"],
              "grid_minor": 0.060, "grid_major": 0.110, "contour": 0.16, "contour_index": 0.30, "tick": 0.30},
}


def field(nx, ny, aspect):
    """A smooth terrain over x in [0, aspect], y in [0, 1]: a few ridges and basins plus gentle noise."""
    rng = np.random.default_rng(20261126)
    xs = np.linspace(0, aspect, nx)
    ys = np.linspace(0, 1, ny)
    X, Y = np.meshgrid(xs, ys)
    Z = np.zeros_like(X)
    hills = [(1.30, 0.30, 0.34, 1.0), (1.55, 0.78, 0.22, 0.75), (0.25, 0.85, 0.28, 0.6), (0.85, 0.55, 0.18, -0.55),
             (1.65, 0.12, 0.16, 0.45), (0.10, 0.20, 0.20, 0.35), (1.05, 0.95, 0.20, 0.40)]
    for cx, cy, r, h in hills:
        Z += h * np.exp(-(((X - cx * aspect / 1.7777) ** 2) + (Y - cy) ** 2) / (2 * r * r))
    for k in range(6):
        fx, fy = rng.uniform(1.5, 5.5, 2)
        ph = rng.uniform(0, 2 * math.pi, 2)
        Z += 0.06 / (k + 1) * np.sin(fx * X * 2.1 + ph[0]) * np.cos(fy * Y * 2.7 + ph[1])
    return xs, ys, Z


def marching_squares(xs, ys, Z, level):
    """Segments of the iso-line Z == level (linear interpolation), as ((x0, y0), (x1, y1))."""
    segs = []
    a, b, c, d = Z[:-1, :-1], Z[:-1, 1:], Z[1:, 1:], Z[1:, :-1]      # tl, tr, br, bl
    lo = np.minimum(np.minimum(a, b), np.minimum(c, d))
    hi = np.maximum(np.maximum(a, b), np.maximum(c, d))
    for j, i in zip(*np.nonzero((lo < level) & (hi > level))):
        x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
        v = [Z[j, i], Z[j, i + 1], Z[j + 1, i + 1], Z[j + 1, i]]
        corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        pts = []
        for e in range(4):
            p, q = v[e], v[(e + 1) % 4]
            if (p < level) != (q < level):
                t = (level - p) / (q - p)
                (ax, ay), (bx, by) = corners[e], corners[(e + 1) % 4]
                pts.append((ax + t * (bx - ax), ay + t * (by - ay)))
        if len(pts) == 2:
            segs.append((pts[0], pts[1]))
        elif len(pts) == 4:
            segs.append((pts[0], pts[1]))
            segs.append((pts[2], pts[3]))
    return segs


def join(segs):
    """Join segments into polylines by shared end points."""
    key = lambda p: (round(p[0], 6), round(p[1], 6))
    ends = {}
    for idx, (p, q) in enumerate(segs):
        ends.setdefault(key(p), []).append((idx, 0))
        ends.setdefault(key(q), []).append((idx, 1))
    used = [False] * len(segs)
    lines = []
    for s in range(len(segs)):
        if used[s]:
            continue
        used[s] = True
        line = [segs[s][0], segs[s][1]]
        for direction in (1, 0):
            while True:
                tail = line[-1] if direction else line[0]
                nxt = None
                for idx, end in ends.get(key(tail), []):
                    if not used[idx]:
                        nxt = (idx, end)
                        break
                if nxt is None:
                    break
                idx, end = nxt
                used[idx] = True
                other = segs[idx][1 - end]
                if direction:
                    line.append(other)
                else:
                    line.insert(0, other)
        lines.append(line)
    return lines


def chaikin(line, n=2):
    for _ in range(n):
        if len(line) < 3:
            return line
        out = [line[0]]
        for p, q in zip(line[:-1], line[1:]):
            out.append((0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]))
            out.append((0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]))
        out.append(line[-1])
        line = out
    return line


def svg(width, height, pal):
    aspect = width / height
    s = height / 2160.0                                    # scale relative to the 4K design
    nx, ny = int(200 * aspect), 200
    xs, ys, Z = field(nx, ny, aspect)
    zmin, zmax = float(Z.min()), float(Z.max())
    levels = np.linspace(zmin, zmax, 24)[1:-1]
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (width, height, width, height),
           '<defs>',
           '<linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="%s"/>'
           '<stop offset="1" stop-color="%s"/></linearGradient>' % (pal["top"], pal["bottom"]),
           '<radialGradient id="glow" cx="0.78" cy="0.30" r="0.65"><stop offset="0" stop-color="%s" stop-opacity="0.55"/>'
           '<stop offset="1" stop-color="%s" stop-opacity="0"/></radialGradient>' % (pal["glow"], pal["glow"]),
           # contours fade out toward the centre-left, where windows and the sign-in card sit
           '<radialGradient id="fade" cx="0.36" cy="0.52" r="0.62"><stop offset="0" stop-color="#fff" stop-opacity="0.18"/>'
           '<stop offset="0.55" stop-color="#fff" stop-opacity="0.55"/><stop offset="1" stop-color="#fff" stop-opacity="1"/>'
           '</radialGradient>',
           '<mask id="m"><rect width="100%" height="100%" fill="url(#fade)"/></mask>',
           '</defs>',
           '<rect width="100%" height="100%" fill="url(#g)"/>',
           '<rect width="100%" height="100%" fill="url(#glow)"/>']
    # survey grid
    minor, major = 60 * s, 300 * s
    g = ['<g stroke="%s" fill="none">' % pal["line"]]
    x = 0.0
    while x <= width:
        is_major = abs((x / major) - round(x / major)) < 1e-6
        g.append('<line x1="%.1f" y1="0" x2="%.1f" y2="%d" stroke-opacity="%.3f" stroke-width="%.2f"/>'
                 % (x, x, height, pal["grid_major"] if is_major else pal["grid_minor"], (1.3 if is_major else 1.0) * max(s, 0.5)))
        x += minor
    y = 0.0
    while y <= height:
        is_major = abs((y / major) - round(y / major)) < 1e-6
        g.append('<line x1="0" y1="%.1f" x2="%d" y2="%.1f" stroke-opacity="%.3f" stroke-width="%.2f"/>'
                 % (y, width, y, pal["grid_major"] if is_major else pal["grid_minor"], (1.3 if is_major else 1.0) * max(s, 0.5)))
        y += minor
    g.append('</g>')
    out += g
    # contours
    sx, sy = width / aspect, height
    c = ['<g fill="none" stroke-linejoin="round" stroke-linecap="round" mask="url(#m)">']
    for k, lv in enumerate(levels):
        index = (k % 5 == 2)
        for line in join(marching_squares(xs, ys, Z, lv)):
            if len(line) < 4:
                continue
            pts = chaikin(line)
            d = "M" + " L".join("%.1f %.1f" % (px * sx, py * sy) for px, py in pts)
            c.append('<path d="%s" stroke="%s" stroke-opacity="%.3f" stroke-width="%.2f"/>'
                     % (d, pal["index"] if index else pal["line"], pal["contour_index"] if index else pal["contour"],
                        (2.4 if index else 1.5) * max(s, 0.55)))
    c.append('</g>')
    out += c
    # neatline ticks along the left and bottom edges, and registration crosses on a few major intersections
    t = ['<g stroke="%s" stroke-opacity="%.3f" fill="none" stroke-width="%.2f">' % (pal["line"], pal["tick"], 1.4 * max(s, 0.5))]
    x = minor
    while x < width:
        big = abs((x / major) - round(x / major)) < 1e-6
        t.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (x, height, x, height - (22 if big else 10) * s))
        x += minor
    y = minor
    while y < height:
        big = abs((y / major) - round(y / major)) < 1e-6
        t.append('<line x1="0" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (y, (22 if big else 10) * s, y))
        y += minor
    for gx, gy in ((5, 1), (10, 2), (11, 5), (2, 6), (7, 4), (12, 1)):
        cx, cy = gx * major, gy * major
        if cx < width - 40 * s and cy < height - 40 * s:
            arm = 14 * s
            t.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (cx - arm, cy, cx + arm, cy))
            t.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>' % (cx, cy - arm, cx, cy + arm))
    t.append('</g>')
    out += t
    out.append('</svg>')
    return "\n".join(out) + "\n"


def main():
    rsvg = "rsvg-convert"
    tmp = tempfile.mkdtemp(prefix="quorate-wallpapers-")
    for variant, folder in (("dark", "images_dark"), ("light", "images")):
        d = os.path.join(OUT, folder)
        os.makedirs(d, exist_ok=True)
        for w, h in SIZES:
            text = svg(w, h, PALETTES[variant])
            src = os.path.join(tmp, "%s-%dx%d.svg" % (variant, w, h))
            open(src, "w").write(text)
            png = os.path.join(d, "%dx%d.png" % (w, h))
            subprocess.run([rsvg, "-w", str(w), "-h", str(h), "-o", png, src], check=True)
            print(png, os.path.getsize(png))
    subprocess.run([rsvg, "-w", "400", "-h", "225", "-o", os.path.join(OUT, "screenshot.png"),
                    os.path.join(tmp, "dark-3840x2160.svg")], check=True)
    shutil.rmtree(tmp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
