"""Quorate artwork shared by the desktop and boot generators: tokens, colors and the "quorum rings" drawing.

Standard library only. Everything is derived from src/brand/tokens.json (the one source of colors) and the mark's
fixed geometry (src/brand/quorate-mark.svg: ring centre (30,30), r=20, stroke 7, dash 17.415 / gap 14, offset 8.69,
tail (41,41)-(55,55), core r=5.5).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
TOKENS = json.loads((REPO / "src/brand/tokens.json").read_text())

# Mark geometry, in units of the ring radius (r = 20 in the 64x64 mark).
MARK = {"stroke": 7 / 20, "dash": 17.415 / 20, "gap": 14 / 20, "offset": 8.69 / 20,
        "tail0": 11 / 20, "tail1": 25 / 20, "core": 5.5 / 20, "centre": 30, "r": 20}


def theme(name: str) -> dict:
    return TOKENS["themes"][name]


def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_hex(c) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(v))) for v in c)


def mix(a: str, b: str, t: float) -> str:
    """Blend colour a toward b by t (0..1)."""
    ca, cb = hex_rgb(a), hex_rgb(b)
    return rgb_hex([ca[i] + (cb[i] - ca[i]) * t for i in range(3)])


def kde(h: str) -> str:
    """'#RRGGBB' as KDE's 'r,g,b'."""
    return "%d,%d,%d" % hex_rgb(h)


def luminance(h: str) -> float:
    def ch(v):
        v = v / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = hex_rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def mark_svg(size: float, x: float = 0, y: float = 0, grad_id: str = "qm", colors=None, flat: str | None = None,
             core: str | None = None) -> str:
    """The Quorate mark as an SVG fragment drawn in a size x size box at (x, y)."""
    c0, c1 = colors or (TOKENS["themes"]["consumer-dark"]["accent"], TOKENS["themes"]["consumer-dark"]["accent_2"])
    s = size / 64
    paint = flat or f"url(#{grad_id})"
    out = []
    if not flat:
        out.append(f'<defs><linearGradient id="{grad_id}" x1="8" y1="8" x2="56" y2="56" gradientUnits="userSpaceOnUse">'
                   f'<stop offset="0" stop-color="{c0}"/><stop offset="1" stop-color="{c1}"/></linearGradient></defs>')
    out.append(f'<g transform="translate({x:.3f} {y:.3f}) scale({s:.5f})">'
               f'<circle cx="30" cy="30" r="20" fill="none" stroke="{paint}" stroke-width="7" stroke-linecap="round" '
               f'stroke-dasharray="17.415 14" stroke-dashoffset="8.69"/>'
               f'<line x1="41" y1="41" x2="55" y2="55" stroke="{paint}" stroke-width="7" stroke-linecap="round"/>'
               f'<circle cx="30" cy="30" r="5.5" fill="{core or paint}"/></g>')
    return "".join(out)


def ring_arcs(cx: float, cy: float, r: float, width: float, paint: str, extra: str = "", turn: float = 0.0) -> str:
    """The mark's four arcs (gaps at 45/135/225/315 degrees) around (cx, cy) with radius r, turned clockwise by
    `turn` degrees. The turn moves the dash pattern instead of transforming the element, so a filter on it keeps an
    upright filter region (no clipped glow edges)."""
    off = MARK["offset"] * r - math.radians(turn) * r
    return (f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" fill="none" stroke="{paint}" '
            f'stroke-width="{width:.2f}" stroke-linecap="round" stroke-dasharray="{MARK["dash"] * r:.3f} '
            f'{MARK["gap"] * r:.3f}" stroke-dashoffset="{off:.3f}" {extra}/>')


def wallpaper_svg(width: int, height: int, variant: str) -> str:
    """Quorate Night ('dark') or Day ('light'): concentric quorum rings made of light, sized for width x height.

    Abstract on purpose: the inner ring repeats the mark's four arcs, the outer orbits carry seven members of which
    four are lit (a quorum), and wide soft bands of violet and cyan light sweep behind them.
    """
    dark = variant == "dark"
    t = theme("consumer-dark" if dark else "consumer-light")
    W, H = width, height
    u = H / 1000.0                       # one design unit = 1/1000 of the height
    a0, a1 = t["accent"], t["accent_2"]
    if not dark:
        a0, a1 = "#6A4BF5", "#12B4D4"
    cx, cy = W * 0.60, H * 0.50          # right of centre; desktop icons and windows keep the left calm
    base0, base1, base2 = (("#111526", "#0B0E14", "#07080C") if dark else ("#FCFCFF", "#F4F6FB", "#E8ECF6"))
    orbit = "#FFFFFF" if dark else "#1C2333"
    k = 1.0 if dark else 0.82            # overall light intensity
    defs, body = [], []

    def lin(id_, x1, y1, x2, y2, stops):
        defs.append(f'<linearGradient id="{id_}" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                    f'gradientUnits="userSpaceOnUse">' + "".join(
                        f'<stop offset="{o}" stop-color="{c}" stop-opacity="{a:.3f}"/>' for o, c, a in stops)
                    + "</linearGradient>")

    def rad(id_, x, y, r, stops):
        defs.append(f'<radialGradient id="{id_}" cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" gradientUnits="userSpaceOnUse">'
                    + "".join(f'<stop offset="{o}" stop-color="{c}" stop-opacity="{a:.3f}"/>' for o, c, a in stops)
                    + "</radialGradient>")

    def blur(id_, sd):
        # Filter regions in user space covering the whole picture: no clipped glows, in any renderer.
        defs.append(f'<filter id="{id_}" filterUnits="userSpaceOnUse" x="{-W * 0.1:.0f}" y="{-H * 0.1:.0f}" '
                    f'width="{W * 1.2:.0f}" height="{H * 1.2:.0f}"><feGaussianBlur stdDeviation="{sd:.2f}"/></filter>')

    lin("base", 0, 0, W, H, [(0, base0, 1), (0.5, base1, 1), (1, base2, 1)])
    # Colour fields: a violet nebula up and left of the rings, a cyan bloom below right, a faint violet floor glow.
    rad("neb", cx - 330 * u, cy - 230 * u, 760 * u, [(0, a0, 0.55 * k), (0.42, a0, 0.20 * k), (1, a0, 0)])
    rad("bloom", cx + 260 * u, cy + 300 * u, 640 * u, [(0, a1, 0.36 * k), (0.5, a1, 0.10 * k), (1, a1, 0)])
    rad("floor", W * 0.12, H * 1.05, H * 0.85, [(0, a0, (0.20 if dark else 0.10)), (1, a0, 0)])
    rad("vig", W * 0.55, H * 0.48, max(W, H) * 0.74, [(0.55, "#000000", 0), (1, "#000000", 0.45 if dark else 0)])
    lin("ring", cx - 200 * u, cy - 200 * u, cx + 200 * u, cy + 200 * u, [(0, a0, 1), (1, a1, 1)])
    lin("ringwide", cx - 700 * u, cy - 700 * u, cx + 700 * u, cy + 700 * u, [(0, a0, 1), (1, a1, 1)])
    rad("sweep", 0, 0, 1, [(0, mix(a0, a1, 0.5), 0.13 * k), (0.6, mix(a0, a1, 0.5), 0.04 * k),
                           (1, mix(a0, a1, 0.5), 0)])
    rad("orb", cx, cy, 135 * u, [(0, "#FFFFFF", 0.95 if dark else 0.9), (0.16, mix(a0, a1, 0.55), 0.95),
                                 (0.42, mix(a0, a1, 0.5), 0.35 * k), (1, mix(a0, a1, 0.5), 0)])
    blur("b_big", 46 * u)
    blur("b_mid", 16 * u)
    blur("b_small", 5 * u)
    blur("b_node", 8 * u)
    defs.append(f'<filter id="grain" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">'
                f'<feTurbulence type="fractalNoise" baseFrequency="{0.75 / max(1.0, u):.4f}" numOctaves="2" seed="11" '
                f'stitchTiles="stitch" result="n"/>'
                f'<feColorMatrix in="n" type="matrix" values="0 0 0 0 {1 if dark else 0}  0 0 0 0 {1 if dark else 0}  '
                f'0 0 0 0 {1 if dark else 0}  0 0 0 {0.11 if dark else 0.07} -{0.035 if dark else 0.022}"/></filter>')

    body.append(f'<rect width="{W}" height="{H}" fill="url(#base)"/>')
    for g in ("floor", "neb", "bloom"):
        body.append(f'<rect width="{W}" height="{H}" fill="url(#{g})"/>')
    # A long soft sweep of light through the rings, upper left to lower right (an ellipse: no edges anywhere).
    body.append(f'<g transform="translate({cx:.1f} {cy:.1f}) rotate(32) scale({1500 * u:.1f} {260 * u:.1f})">'
                f'<circle r="1" fill="url(#sweep)"/></g>')
    # Outer light bands: very wide, soft quorum arcs.
    body.append(ring_arcs(cx, cy, 690 * u, 80 * u, "url(#ringwide)",
                          f'opacity="{0.16 * k:.3f}" filter="url(#b_big)"', turn=22.5))
    # Orbits.
    hair = max(1.0, 1.5 * u)
    for rr, op, dash in ((455 * u, 0.10, None), (600 * u, 0.07, (2.2 * u, 12 * u)), (800 * u, 0.05, None),
                         (330 * u, 0.06, None)):
        d = f' stroke-dasharray="{dash[0]:.2f} {dash[1]:.2f}" stroke-linecap="round"' if dash else ""
        body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rr:.1f}" fill="none" stroke="{orbit}" '
                    f'stroke-opacity="{op * (1 if dark else 1.2):.3f}" stroke-width="{hair:.2f}"{d}/>')
    # Middle ring: the mark's arcs again, thin, turned a half step.
    body.append(ring_arcs(cx, cy, 330 * u, 16 * u, "url(#ringwide)",
                          f'opacity="{0.55 * k:.3f}" filter="url(#b_mid)"', turn=45))
    body.append(ring_arcs(cx, cy, 330 * u, 3.2 * u, "url(#ringwide)",
                          f'opacity="{0.85:.3f}"', turn=45))
    # Inner ring: the mark itself, made of light.
    r1, s1 = 185 * u, 32 * u
    body.append(ring_arcs(cx, cy, r1, s1 * 2.4, "url(#ring)", f'opacity="{0.55 * k:.3f}" filter="url(#b_big)"'))
    body.append(ring_arcs(cx, cy, r1, s1 * 1.1, "url(#ring)", f'opacity="{0.6 * k:.3f}" filter="url(#b_small)"'))
    body.append(ring_arcs(cx, cy, r1, s1, "url(#ring)", 'opacity="1"'))
    body.append(ring_arcs(cx, cy, r1 - s1 * 0.2, max(1.0, s1 * 0.09), "#FFFFFF", f'opacity="{0.35 if dark else 0.6}"'))
    # Core: an orb of light rather than a flat disc.
    body.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{135 * u:.1f}" fill="url(#orb)"/>')
    # The quorum: seven members on the 430 orbit, four of them lit.
    ro = 455 * u
    for ang, lit, size in [(-131, True, 8.5), (-79, False, 5.0), (-31, True, 6.5), (24, False, 4.5),
                           (98, True, 7.5), (153, False, 4.5), (207, True, 6.0)]:
        x = cx + ro * math.cos(math.radians(ang))
        y = cy + ro * math.sin(math.radians(ang))
        s = size * u
        if lit:
            col = mix(a0, a1, min(1.0, max(0.0, (x - (cx - ro)) / (2 * ro))))
            body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{s * 2.8:.1f}" fill="{col}" '
                        f'opacity="{0.7 if dark else 0.45}" filter="url(#b_node)"/>')
            body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{s:.1f}" fill="{col}"/>')
            body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{s * 0.45:.1f}" fill="#FFFFFF" opacity=".85"/>')
        else:
            body.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{s:.1f}" fill="{base1}" stroke="{orbit}" '
                        f'stroke-opacity="{0.32 if dark else 0.30}" stroke-width="{max(1.0, 1.6 * u):.2f}"/>')
    body.append(f'<rect width="{W}" height="{H}" fill="url(#vig)"/>')
    body.append(f'<rect width="{W}" height="{H}" fill="#808080" filter="url(#grain)"/>')
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
                      "<defs>"] + defs + ["</defs>"] + body + ["</svg>"])


WALLPAPER_SIZES = [(3840, 2160), (2560, 1600), (1920, 1080)]
