#!/usr/bin/env python3
"""Generate the Quorate Desktop theme files from src/brand/tokens.json.

Run from anywhere: `python3 src/desktop/consumer/tools/gen_desktop.py`. It rewrites, under src/desktop/consumer/:
color-schemes/, xdg/kdeglobals (with the Night colors in it), konsole/QuorateNight.colorscheme,
plasma/desktoptheme/quorate/ (the Plasma style SVGs) and wallpapers/src/*.svg (rendered to PNG at RPM build time by
render-wallpapers.sh). The output is committed; tests/test_desktop_consumer.py checks it is in sync with the tokens.
Standard library only.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quorate_art as qa  # noqa: E402

HERE = Path(__file__).resolve().parents[1]          # src/desktop/consumer
NIGHT, DAY = qa.theme("consumer-dark"), qa.theme("consumer-light")
FONT_UI, FONT_MONO = "Inter", "JetBrains Mono"


# ----------------------------------------------------------------------------------------------- color schemes
def palette(t: dict, dark: bool) -> dict:
    """KDE color groups from one token theme."""
    m = qa.mix
    if dark:
        window, window_alt = t["surface"], t["surface_2"]
        view, view_alt = m(t["bg"], t["surface"], 0.45), t["surface"]
        button, button_alt = t["surface_2"], m(t["surface_2"], t["border"], 0.5)
        header, header_inactive = t["surface"], m(t["bg"], t["surface"], 0.6)
        tooltip = t["surface_2"]
        compl = t["bg"]
        link = m(t["accent"], "#FFFFFF", 0.30)       # AA on the dark views (the raw accent is ~3.7:1)
        active = m(t["accent_2"], "#FFFFFF", 0.10)
        visited = m(t["accent"], t["danger"], 0.35)
        inactive = t["muted"]
        sel, sel_alt = m(t["accent"], t["bg"], 0.10), m(t["accent"], t["bg"], 0.35)   # white text >= 4.5:1
        focus, hover = m(t["accent"], "#FFFFFF", 0.12), t["accent_2"]
    else:
        window, window_alt = t["bg"], t["surface_2"]
        view, view_alt = t["surface"], m(t["surface"], t["surface_2"], 0.6)
        button, button_alt = t["surface"], t["surface_2"]
        header, header_inactive = t["surface_2"], t["bg"]
        tooltip = t["surface"]
        compl = qa.theme("consumer-dark")["bg"]
        link = t["accent"]
        active = m(t["accent_2"], "#000000", 0.15)
        visited = m(t["accent"], t["danger"], 0.40)
        inactive = t["muted"]
        sel, sel_alt = t["accent"], m(t["accent"], "#FFFFFF", 0.55)
        focus, hover = t["accent"], t["accent_2"]
    fg = t["text"]

    def group(bg, bg_alt, fg_=fg, inact=inactive, lnk=link, act=active):
        return {"BackgroundNormal": bg, "BackgroundAlternate": bg_alt, "DecorationFocus": focus,
                "DecorationHover": hover, "ForegroundActive": act, "ForegroundInactive": inact,
                "ForegroundLink": lnk, "ForegroundNegative": t["danger"], "ForegroundNeutral": t["warning"],
                "ForegroundNormal": fg_, "ForegroundPositive": t["success"], "ForegroundVisited": visited}

    night = qa.theme("consumer-dark")
    groups = {
        "Colors:Button": group(button, button_alt),
        "Colors:Complementary": group(compl, night["surface"], fg_=night["text"], inact=night["muted"],
                                      lnk=qa.mix(night["accent"], "#FFFFFF", 0.30), act=night["accent_2"]),
        "Colors:Header": group(header, window),
        "Colors:Header][Inactive": group(header_inactive, header),
        "Colors:Selection": {**group(sel, sel_alt, fg_=t["on_accent"], inact=qa.mix(t["on_accent"], sel, 0.25),
                                     lnk="#FFE8A3", act=t["on_accent"]),
                             "ForegroundNegative": qa.mix(t["danger"], "#FFFFFF", 0.5),
                             "ForegroundNeutral": qa.mix(t["warning"], "#FFFFFF", 0.5),
                             "ForegroundPositive": qa.mix(t["success"], "#FFFFFF", 0.5)},
        "Colors:Tooltip": group(tooltip, window),
        "Colors:View": group(view, view_alt),
        "Colors:Window": group(window, window_alt),
    }
    wm = {"activeBackground": header, "activeBlend": fg, "activeForeground": fg,
          "inactiveBackground": header_inactive, "inactiveBlend": inactive, "inactiveForeground": inactive}
    return {"groups": groups, "wm": wm}


def colors_file(name: str, scheme_id: str, t: dict, dark: bool) -> str:
    p = palette(t, dark)
    out = ["# Quorate " + name + " - generated from src/brand/tokens.json by src/desktop/consumer/tools/gen_desktop.py",
           "# SPDX-License-Identifier: MIT", ""]
    out += ["[ColorEffects:Disabled]", "Color=56,56,56", "ColorAmount=0", "ColorEffect=0", "ContrastAmount=0.65",
            "ContrastEffect=1", "IntensityAmount=0.1", "IntensityEffect=2", "",
            "[ColorEffects:Inactive]", "ChangeSelectionColor=true", "Color=112,111,110", "ColorAmount=0.025",
            "ColorEffect=2", "ContrastAmount=0.1", "ContrastEffect=2", "Enable=false", "IntensityAmount=0",
            "IntensityEffect=0", ""]
    for g in sorted(p["groups"]):
        out.append(f"[{g}]")
        out += [f"{k}={qa.kde(v)}" for k, v in sorted(p["groups"][g].items())]
        out.append("")
    out += ["[General]", f"ColorScheme={scheme_id}", f"Name=Quorate {name}", "shadeSortColumn=true", "",
            "[KDE]", "contrast=4", "", "[WM]"]
    out += [f"{k}={qa.kde(v)}" for k, v in sorted(p["wm"].items())]
    return "\n".join(out) + "\n"


def kdeglobals() -> str:
    """/etc/xdg/kdeglobals: what a new user gets before ever opening System Settings (Quorate Night)."""
    scheme = colors_file("Night", "QuorateNight", NIGHT, True)
    body = scheme.split("\n", 3)[3]                     # drop the header comment lines
    body = body.replace("[General]\nColorScheme=QuorateNight\nName=Quorate Night\nshadeSortColumn=true\n", "")
    return ("# Quorate Desktop defaults for every user (KDE reads /etc/xdg after the user's own ~/.config).\n"
            "# Generated by src/desktop/consumer/tools/gen_desktop.py from src/brand/tokens.json.\n"
            "[General]\n"
            "ColorScheme=QuorateNight\n"
            "fixed=" + FONT_MONO + ",10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1\n"
            "font=" + FONT_UI + ",10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1\n"
            "menuFont=" + FONT_UI + ",10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1\n"
            "smallestReadableFont=" + FONT_UI + ",8,-1,5,400,0,0,0,0,0,0,0,0,0,0,1\n"
            "toolBarFont=" + FONT_UI + ",9,-1,5,400,0,0,0,0,0,0,0,0,0,0,1\n"
            "shadeSortColumn=true\n"
            "TerminalApplication=konsole\n"
            "TerminalService=org.kde.konsole.desktop\n\n"
            "[Icons]\n"
            "Theme=Quorate\n\n"
            "[KDE]\n"
            "LookAndFeelPackage=org.quorate.desktop\n"
            "SingleClick=false\n"
            "widgetStyle=Breeze\n"
            "AnimationDurationFactor=0.85\n\n"
            + body.replace("[KDE]\ncontrast=4\n", "").replace("\n\n\n", "\n\n")
            + "activeFont=" + FONT_UI + ",10,-1,5,600,0,0,0,0,0,0,0,0,0,0,1\n")


# ------------------------------------------------------------------------------------------------------ Konsole
def konsole_scheme() -> str:
    t = NIGHT
    ansi = [("Color0", "#1C2333", "#4A5570"), ("Color1", t["danger"], "#FCA5A5"), ("Color2", t["success"], "#6EE7B7"),
            ("Color3", t["warning"], "#FDE68A"), ("Color4", t["info"], "#93C5FD"), ("Color5", "#A78BFA", "#C4B5FD"),
            ("Color6", t["accent_2"], "#67E8F9"), ("Color7", "#C9D1E0", "#FFFFFF")]
    out = ["# Quorate Night for Konsole - generated by src/desktop/consumer/tools/gen_desktop.py", ""]
    out += ["[Background]", f"Color={qa.kde(t['bg'])}", "", "[BackgroundFaint]", f"Color={qa.kde(t['bg'])}", "",
            "[BackgroundIntense]", f"Color={qa.kde(t['surface'])}", ""]
    for name, normal, bright in ansi:
        out += [f"[{name}]", f"Color={qa.kde(normal)}", "", f"[{name}Faint]", f"Color={qa.kde(qa.mix(normal, t['bg'], 0.35))}",
                "", f"[{name}Intense]", f"Color={qa.kde(bright)}", ""]
    out += ["[Foreground]", f"Color={qa.kde(t['text'])}", "", "[ForegroundFaint]", f"Color={qa.kde(t['muted'])}", "",
            "[ForegroundIntense]", "Color=255,255,255", "",
            "[General]", "Anchor=0.5,0.5", "Blur=true", "ColorRandomization=false",
            "Description=Quorate Night", "FillStyle=Tile", "Opacity=0.9", "Wallpaper=", "WallpaperFlipType=NoFlip",
            "WallpaperOpacity=1"]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------------------------------------- Plasma style
STYLE = """<style type="text/css" id="current-color-scheme">
.ColorScheme-Text{color:#E6EAF2;}
.ColorScheme-Background{color:#141924;}
.ColorScheme-Highlight{color:#7C5CFF;}
.ColorScheme-ViewBackground{color:#10141D;}
</style>"""


def _corner(name: str, x: float, y: float, r: float, quadrant: str, inner: str) -> str:
    """One rounded corner element of size r x r at (x, y); `inner` draws its content in a local 0..r box
    (top-left orientation) and is mirrored for the other corners."""
    tf = {"topleft": f"translate({x} {y})", "topright": f"translate({x + r} {y}) scale(-1 1)",
          "bottomleft": f"translate({x} {y + r}) scale(1 -1)", "bottomright": f"translate({x + r} {y + r}) scale(-1 -1)"}
    return f'<g id="{name}" transform="{tf[quadrant]}"><rect width="{r}" height="{r}" fill="none"/>{inner}</g>'


def frame_svg(r: int, fill: float, line: float, shadow: int, shadow_alpha: float, margins: tuple[int, int, int, int],
              shine: float = 0.0, gloss: bool = False) -> str:
    """A Plasma FrameSvg: nine frame parts (+ mask-*), hint-* margins and, when shadow > 0, shadow-* parts.

    r: corner radius = border size; fill: background opacity (ColorScheme-Background); line: hairline opacity
    (ColorScheme-Text); shine: extra top highlight opacity; margins: content margins (top, right, bottom, left).
    """
    C = 32                     # stretchable centre size
    parts = []
    # --- frame (drawn around origin O)
    ox, oy = 0, 0

    def quarter(fill_op, line_op, sh):
        # local top-left corner box 0..r: quarter disc + hairline ring of 1px
        d_fill = f"M 0 {r} A {r} {r} 0 0 1 {r} 0 L {r} {r} Z"
        d_line = (f"M 0 {r} A {r} {r} 0 0 1 {r} 0 L {r} 1 A {r - 1} {r - 1} 0 0 0 1 {r} Z")
        s = (f'<path d="{d_fill}" class="ColorScheme-Background" style="fill:currentColor" fill-opacity="{fill_op}"/>'
             f'<path d="{d_line}" class="ColorScheme-Text" style="fill:currentColor" fill-opacity="{line_op}"/>')
        return s

    for name, q, x, y in (("topleft", "topleft", ox, oy), ("topright", "topright", ox + r + C, oy),
                          ("bottomleft", "bottomleft", ox, oy + r + C), ("bottomright", "bottomright", ox + r + C, oy + r + C)):
        top = q.startswith("top")
        parts.append(_corner(name, x, y, r, q, quarter(fill, line + (shine if top else 0), 0)))
    bg = f'class="ColorScheme-Background" style="fill:currentColor" fill-opacity="{fill}"'
    ln = 'class="ColorScheme-Text" style="fill:currentColor"'
    parts.append(f'<g id="top"><rect x="{ox + r}" y="{oy}" width="{C}" height="{r}" {bg}/>'
                 f'<rect x="{ox + r}" y="{oy}" width="{C}" height="1" {ln} fill-opacity="{line + shine}"/></g>')
    parts.append(f'<g id="bottom"><rect x="{ox + r}" y="{oy + r + C}" width="{C}" height="{r}" {bg}/>'
                 f'<rect x="{ox + r}" y="{oy + 2 * r + C - 1}" width="{C}" height="1" {ln} fill-opacity="{line}"/></g>')
    parts.append(f'<g id="left"><rect x="{ox}" y="{oy + r}" width="{r}" height="{C}" {bg}/>'
                 f'<rect x="{ox}" y="{oy + r}" width="1" height="{C}" {ln} fill-opacity="{line}"/></g>')
    parts.append(f'<g id="right"><rect x="{ox + r + C}" y="{oy + r}" width="{r}" height="{C}" {bg}/>'
                 f'<rect x="{ox + 2 * r + C - 1}" y="{oy + r}" width="1" height="{C}" {ln} fill-opacity="{line}"/></g>')
    parts.append(f'<g id="center"><rect x="{ox + r}" y="{oy + r}" width="{C}" height="{C}" {bg}/></g>')
    # --- masks (the blur region): the same shape, opaque
    mx, my = 200, 0
    disc = f"M 0 {r} A {r} {r} 0 0 1 {r} 0 L {r} {r} Z"
    for name, q, x, y in (("mask-topleft", "topleft", mx, my), ("mask-topright", "topright", mx + r + C, my),
                          ("mask-bottomleft", "bottomleft", mx, my + r + C),
                          ("mask-bottomright", "bottomright", mx + r + C, my + r + C)):
        parts.append(_corner(name, x, y, r, q, f'<path d="{disc}" fill="#000"/>'))
    parts.append(f'<rect id="mask-top" x="{mx + r}" y="{my}" width="{C}" height="{r}" fill="#000"/>')
    parts.append(f'<rect id="mask-bottom" x="{mx + r}" y="{my + r + C}" width="{C}" height="{r}" fill="#000"/>')
    parts.append(f'<rect id="mask-left" x="{mx}" y="{my + r}" width="{r}" height="{C}" fill="#000"/>')
    parts.append(f'<rect id="mask-right" x="{mx + r + C}" y="{my + r}" width="{r}" height="{C}" fill="#000"/>')
    parts.append(f'<rect id="mask-center" x="{mx + r}" y="{my + r}" width="{C}" height="{C}" fill="#000"/>')
    # --- hints: content margins and insets
    t_, r_, b_, l_ = margins
    hx, hy = 120, 0
    parts += [f'<rect id="hint-top-margin" x="{hx}" y="{hy}" width="4" height="{t_}" fill="#f0f" fill-opacity="0"/>',
              f'<rect id="hint-right-margin" x="{hx + 10}" y="{hy}" width="{r_}" height="4" fill="#f0f" fill-opacity="0"/>',
              f'<rect id="hint-bottom-margin" x="{hx + 30}" y="{hy}" width="4" height="{b_}" fill="#f0f" fill-opacity="0"/>',
              f'<rect id="hint-left-margin" x="{hx + 40}" y="{hy}" width="{l_}" height="4" fill="#f0f" fill-opacity="0"/>']
    # --- shadow (only outside the frame; a soft, slightly lower shadow)
    if shadow:
        s = shadow
        sx, sy = 0, 300
        S = s + r                      # shadow corner size
        k0 = r / S
        a = shadow_alpha
        stops = (f'<stop offset="0" stop-color="#000" stop-opacity="0"/>'
                 f'<stop offset="{k0 - 0.002:.4f}" stop-color="#000" stop-opacity="0"/>'
                 f'<stop offset="{k0:.4f}" stop-color="#000" stop-opacity="{a:.3f}"/>'
                 f'<stop offset="{k0 + (1 - k0) * 0.35:.4f}" stop-color="#000" stop-opacity="{a * 0.42:.3f}"/>'
                 f'<stop offset="{k0 + (1 - k0) * 0.70:.4f}" stop-color="#000" stop-opacity="{a * 0.12:.3f}"/>'
                 f'<stop offset="1" stop-color="#000" stop-opacity="0"/>')
        lstops = (f'<stop offset="0" stop-color="#000" stop-opacity="{a:.3f}"/>'
                  f'<stop offset=".35" stop-color="#000" stop-opacity="{a * 0.42:.3f}"/>'
                  f'<stop offset=".70" stop-color="#000" stop-opacity="{a * 0.12:.3f}"/>'
                  f'<stop offset="1" stop-color="#000" stop-opacity="0"/>')
        defs = (f'<radialGradient id="sc" cx="{S}" cy="{S}" r="{S}" gradientUnits="userSpaceOnUse">{stops}</radialGradient>'
                f'<linearGradient id="sv" x1="0" y1="{s}" x2="0" y2="0" gradientUnits="userSpaceOnUse">{lstops}</linearGradient>'
                f'<linearGradient id="sh" x1="{s}" y1="0" x2="0" y2="0" gradientUnits="userSpaceOnUse">{lstops}</linearGradient>')
        parts.insert(0, f"<defs>{defs}</defs>")
        cpath = f'<rect width="{S}" height="{S}" fill="url(#sc)"/>'
        for name, q, x, y in (("shadow-topleft", "topleft", sx, sy), ("shadow-topright", "topright", sx + S + C, sy),
                              ("shadow-bottomleft", "bottomleft", sx, sy + S + C),
                              ("shadow-bottomright", "bottomright", sx + S + C, sy + S + C)):
            tf = {"topleft": f"translate({x} {y})", "topright": f"translate({x + S} {y}) scale(-1 1)",
                  "bottomleft": f"translate({x} {y + S}) scale(1 -1)",
                  "bottomright": f"translate({x + S} {y + S}) scale(-1 -1)"}[q]
            parts.append(f'<g id="{name}" transform="{tf}">{cpath}</g>')
        # edges: gradient over the outer s px, transparent over the r px under the frame border
        parts.append(f'<g id="shadow-top" transform="translate({sx + S} {sy})"><rect width="{C}" height="{s}" fill="url(#sv)"/>'
                     f'<rect y="{s}" width="{C}" height="{r}" fill="none"/></g>')
        parts.append(f'<g id="shadow-bottom" transform="translate({sx + S} {sy + S + C + S}) scale(1 -1)">'
                     f'<rect width="{C}" height="{s}" fill="url(#sv)"/><rect y="{s}" width="{C}" height="{r}" fill="none"/></g>')
        parts.append(f'<g id="shadow-left" transform="translate({sx} {sy + S})"><rect width="{s}" height="{C}" fill="url(#sh)"/>'
                     f'<rect x="{s}" width="{r}" height="{C}" fill="none"/></g>')
        parts.append(f'<g id="shadow-right" transform="translate({sx + S + C + S} {sy + S}) scale(-1 1)">'
                     f'<rect width="{s}" height="{C}" fill="url(#sh)"/><rect x="{s}" width="{r}" height="{C}" fill="none"/></g>')
        parts.append(f'<rect id="shadow-center" x="{sx + S}" y="{sy + S}" width="{C}" height="{C}" fill="#000" fill-opacity="0"/>')
        hx2 = 400
        # The shadow reaches s px outside the frame; it sits 30% lower than it is high (light from above).
        top_s, bot_s = round(s * 0.7), s
        for n, w, h in (("top", 2, top_s), ("bottom", 2, bot_s), ("left", s, 2), ("right", s, 2)):
            parts.append(f'<rect id="shadow-hint-{n}-margin" x="{hx2}" y="{sy}" width="{w}" height="{h}" fill="#f0f" fill-opacity="0"/>')
            parts.append(f'<rect id="shadow-hint-{n}-inset" x="{hx2 + 40}" y="{sy}" width="{w}" height="{h}" fill="#0f0" fill-opacity="0"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="480" height="480" viewBox="0 0 480 480">\n'
            "<!-- Quorate Plasma style - generated by src/desktop/consumer/tools/gen_desktop.py. MIT. -->\n"
            f"<defs>{STYLE}</defs>\n" + "\n".join(parts) + "\n</svg>\n")


# Variants: widgets/ (compositing, no blur), translucent/ (blur behind: real glass), solid/ (the person chose an
# opaque panel), opaque/ (no compositor: square, no shadow).
FRAMES = {
    # path: (radius, {variant: fill}, line, shadow, shadow alpha, margins, shine)
    "widgets/panel-background": (18, {"widgets": 0.94, "translucent": 0.66, "solid": 1.0, "opaque": 1.0}, 0.10, 26, 0.38,
                                 (6, 10, 6, 10), 0.05),
    "dialogs/background": (16, {"widgets": 0.97, "translucent": 0.80, "solid": 1.0, "opaque": 1.0}, 0.10, 30, 0.42,
                           (14, 14, 14, 14), 0.05),
    "widgets/tooltip": (12, {"widgets": 0.97, "translucent": 0.84, "solid": 1.0, "opaque": 1.0}, 0.10, 20, 0.36,
                        (10, 12, 10, 12), 0.04),
    "widgets/background": (18, {"widgets": 0.86, "translucent": 0.62, "solid": 1.0, "opaque": 1.0}, 0.09, 24, 0.30,
                           (16, 16, 16, 16), 0.05),
}


def plasma_style() -> dict[str, str]:
    files = {}
    for path, (r, fills, line, sh, sha, margins, shine) in FRAMES.items():
        for variant, fill in fills.items():
            rel = path if variant == "widgets" else f"{variant}/{path}"
            if variant == "opaque":
                files[f"{rel}.svg"] = frame_svg(2, 1.0, line, 0, 0, margins)
            else:
                files[f"{rel}.svg"] = frame_svg(r, fill, line, sh, sha, margins, shine)
    return files


# ---------------------------------------------------------------------------------------------------- write all
def write(rel: str, text: str) -> None:
    p = HERE / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists() or p.read_text() != text:
        p.write_text(text)
        print("wrote", p.relative_to(qa.REPO))


def outputs() -> dict[str, str]:
    out = {
        "color-schemes/QuorateNight.colors": colors_file("Night", "QuorateNight", NIGHT, True),
        "color-schemes/QuorateDay.colors": colors_file("Day", "QuorateDay", DAY, False),
        "xdg/kdeglobals": kdeglobals(),
        "konsole/QuorateNight.colorscheme": konsole_scheme(),
    }
    for rel, text in plasma_style().items():
        out[f"plasma/desktoptheme/quorate/{rel}"] = text
    # The two widgets share their data and small components (one source in plasmoids/common/) and the mark.
    common = HERE / "plasma/plasmoids/common"
    mark = (qa.REPO / "src/brand/quorate-mark.svg").read_text()
    for plasmoid in ("org.quorate.status", "org.quorate.apps"):
        for f in sorted(common.glob("*.*")):
            out[f"plasma/plasmoids/{plasmoid}/contents/ui/{f.name}"] = f.read_text()
        for f in sorted((common / "images").glob("*.svg")):
            # Two inks: light for dark color schemes, dark for light ones (Night text / Day text).
            light = f.read_text()
            out[f"plasma/plasmoids/{plasmoid}/contents/images/{f.stem}-light.svg"] = light
            out[f"plasma/plasmoids/{plasmoid}/contents/images/{f.stem}-dark.svg"] = light.replace(NIGHT["text"], DAY["text"])
        out[f"plasma/plasmoids/{plasmoid}/contents/images/quorate-mark.svg"] = mark
    out["sddm/quorate/assets/quorate-mark.svg"] = mark
    out["plasma/look-and-feel/org.quorate.desktop/contents/splash/images/quorate-mark.svg"] = mark
    rows = []
    for (w, h) in qa.WALLPAPER_SIZES:
        out[f"wallpapers/src/night-{w}x{h}.svg"] = qa.wallpaper_svg(w, h, "dark") + "\n"
        out[f"wallpapers/src/day-{w}x{h}.svg"] = qa.wallpaper_svg(w, h, "light") + "\n"
        rows.append(f"wallpapers/src/night-{w}x{h}.svg /usr/share/wallpapers/QuorateNight/contents/images/{w}x{h}.png {w} {h}")
        rows.append(f"wallpapers/src/day-{w}x{h}.svg /usr/share/wallpapers/QuorateDay/contents/images/{w}x{h}.png {w} {h}")
    rows.append("wallpapers/src/night-1920x1080.svg /usr/share/wallpapers/QuorateNight/contents/screenshot.png 400 225")
    rows.append("wallpapers/src/day-1920x1080.svg /usr/share/wallpapers/QuorateDay/contents/screenshot.png 400 225")
    out["render.list"] = ("# svg (under src/desktop/consumer)  install path  width  height - rendered with rsvg-convert by\n"
                          "# rpms/quorate-desktop-consumer.spec. Generated by tools/gen_desktop.py.\n" + "\n".join(rows) + "\n")
    import json as _json
    for wid, name, desc in (("Quorate", "Quorate", "Quorum rings in violet and cyan light; Day or Night with the color scheme"),
                            ("QuorateNight", "Quorate Night", "Quorum rings in violet and cyan light, on night blue"),
                            ("QuorateDay", "Quorate Day", "Quorum rings in violet and cyan light, on morning white")):
        meta = {"KPackageStructure": "Wallpaper/Images",
                "KPlugin": {"Authors": [{"Name": "Quorate"}], "Description": desc, "Id": wid, "License": "MIT",
                            "Name": name}}
        out[f"wallpapers/{wid}/metadata.json"] = _json.dumps(meta, indent=4) + "\n"
    return out


def contrast_report() -> list[str]:
    lines = []
    for name, t, dark in (("Night", NIGHT, True), ("Day", DAY, False)):
        p = palette(t, dark)["groups"]
        for g in ("Colors:Window", "Colors:View", "Colors:Button", "Colors:Header", "Colors:Tooltip"):
            bgc = p[g]["BackgroundNormal"]
            for fg in ("ForegroundNormal", "ForegroundInactive", "ForegroundLink"):
                lines.append(f"{name} {g} {fg}: {qa.contrast(p[g][fg], bgc):.2f}")
        sel = p["Colors:Selection"]
        lines.append(f"{name} Selection text: {qa.contrast(sel['ForegroundNormal'], sel['BackgroundNormal']):.2f}")
    return lines


if __name__ == "__main__":
    for rel, text in outputs().items():
        write(rel, text)
    if "--contrast" in sys.argv:
        print("\n".join(contrast_report()))
