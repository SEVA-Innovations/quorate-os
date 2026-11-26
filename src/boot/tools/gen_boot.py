#!/usr/bin/env python3
"""Generate the Quorate boot and installer artwork sources (SVG) and the render list for the RPM build.

`python3 src/boot/tools/gen_boot.py` rewrites src/boot/art/{consumer,dod}/*.svg, src/boot/art/wordmark-*.svg and
src/boot/render.list. The RPM build (rpms/quorate-logos.spec) turns every SVG in render.list into the PNG it names
with rsvg-convert (librsvg2-tools: Fedora and EL 9/10 AppStream), so no binary artwork is kept in git.

The wordmark is outlined here from Inter Display SemiBold (SIL OFL 1.1) with fontTools, so the build needs no fonts.
The outline is cached in art/wordmark-path.txt; QUORATE_REBUILD_WORDMARK=1 redraws it (needs fontTools and Inter Display).
Standard library + fontTools (only for the wordmark; the outlined result is committed).
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src/desktop/consumer/tools"))
import quorate_art as qa  # noqa: E402

HERE = ROOT / "src/boot"
ART = HERE / "art"
INTER_DISPLAY = Path("/usr/share/fonts/opentype/inter/InterDisplay-SemiBold.otf")

VARIANTS = {
    # name: tokens theme, mark colours (gradient pair or flat ring + core), wordmark colour on dark
    "consumer": {"theme": "consumer-dark", "ring": ("#7C5CFF", "#22D3EE"), "flat": None, "core": None},
    "dod": {"theme": "dod-dark", "ring": None, "flat": "#8FA3B8", "core": "#A3A86B"},
}


# ------------------------------------------------------------------------------------------------- wordmark
def wordmark_path() -> tuple[str, float, float]:
    """'Quorate' outlined: (path d in font units with y down, advance width, cap height). Cached in art/."""
    cache = ART / "wordmark-path.txt"
    if cache.exists() and not os.environ.get("QUORATE_REBUILD_WORDMARK"):
        d, w, cap = cache.read_text().split("\n")[:3]
        return d, float(w), float(cap)
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont
    font = TTFont(str(INTER_DISPLAY))
    gs = font.getGlyphSet()
    cmap = font.getBestCmap()
    upm = font["head"].unitsPerEm
    tracking = -0.018 * upm                       # as the brand wordmark (src/brand, U1)
    cap = font["OS/2"].sCapHeight
    pen = SVGPathPen(gs)
    x = 0.0
    for ch in "Quorate":
        name = cmap[ord(ch)]
        tp = TransformPen(pen, (1, 0, 0, -1, x, cap))   # flip y, baseline at y=cap so the caps start at 0
        gs[name].draw(tp)
        x += gs[name].width + tracking
    width = x - tracking
    d = pen.getCommands()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(f"{d}\n{width}\n{cap}\n")
    return d, width, cap


def wordmark(x: float, y: float, cap_px: float, fill: str) -> str:
    """The outlined wordmark with its cap height cap_px and its top-left at (x, y)."""
    d, w, cap = wordmark_path()
    k = cap_px / cap
    return f'<path transform="translate({x:.2f} {y:.2f}) scale({k:.5f})" fill="{fill}" d="{d}"/>'


def wordmark_width(cap_px: float) -> float:
    d, w, cap = wordmark_path()
    return w * cap_px / cap


# ------------------------------------------------------------------------------------------------- helpers
def svg(w: int, h: int, body: str, defs: str = "", comment: str = "") -> str:
    c = f"<!-- {comment} -->\n" if comment else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n{c}'
            + (f"<defs>{defs}</defs>\n" if defs else "") + body + "\n</svg>\n")


def mark(v: dict, size: float, x: float, y: float, gid: str = "qm") -> str:
    if v["flat"]:
        return qa.mark_svg(size, x, y, flat=v["flat"], core=v["core"])
    return qa.mark_svg(size, x, y, grad_id=gid, colors=v["ring"])


def lockup(v: dict, height: float, text_fill: str) -> tuple[str, float]:
    """Mark + wordmark side by side, `height` tall; returns (svg body, width)."""
    m = height
    cap = height * 0.40
    gap = height * 0.18
    body = mark(v, m, 0, 0)
    tx = m + gap - m * 0.06
    body += wordmark(tx, (m - cap) / 2 + m * 0.02, cap, text_fill)
    return body, tx + wordmark_width(cap)


# ------------------------------------------------------------------------------------------------- Plymouth
def plymouth(vname: str, v: dict) -> dict[str, str]:
    t = qa.theme(v["theme"])
    a0, a1 = v["ring"] or (t["accent"], t["accent_2"])
    if v["flat"]:
        a0, a1 = v["flat"], t["accent"]
    out = {}
    # Watermark: the mark centred in the image, the wordmark below (centre of image = centre of the mark, so the
    # throbber orbit drawn at the same alignment rings the mark exactly).
    W, H = 360, 460
    m = 84
    cap = 30
    body = mark(v, m, W / 2 - m * 30 / 64, H / 2 - m * 30 / 64)
    ww = wordmark_width(cap)
    body += wordmark(W / 2 - ww / 2, H / 2 + 118, cap, t["text"])
    out["watermark"] = svg(W, H, body, comment="Quorate boot: mark and wordmark (Plymouth watermark)")
    # Throbber: an orbit around the mark, one bright arc turning (36 frames, 10 degrees apart).
    S = 200
    r = 74
    for i in range(36):
        ang = i * 10
        a_start = math.radians(ang - 90)
        a_end = math.radians(ang - 90 + 100)
        x0, y0 = S / 2 + r * math.cos(a_start), S / 2 + r * math.sin(a_start)
        x1, y1 = S / 2 + r * math.cos(a_end), S / 2 + r * math.sin(a_end)
        defs = (f'<linearGradient id="g" x1="{x0:.2f}" y1="{y0:.2f}" x2="{x1:.2f}" y2="{y1:.2f}" '
                f'gradientUnits="userSpaceOnUse"><stop offset="0" stop-color="{a0}" stop-opacity="0"/>'
                f'<stop offset=".55" stop-color="{a0}"/><stop offset="1" stop-color="{a1}"/></linearGradient>')
        body = (f'<circle cx="{S / 2}" cy="{S / 2}" r="{r}" fill="none" stroke="#FFFFFF" stroke-opacity=".07" '
                f'stroke-width="2"/>'
                f'<path d="M {x0:.2f} {y0:.2f} A {r} {r} 0 0 1 {x1:.2f} {y1:.2f}" fill="none" stroke="url(#g)" '
                f'stroke-width="3" stroke-linecap="round"/>'
                f'<circle cx="{x1:.2f}" cy="{y1:.2f}" r="3.6" fill="{a1}"/>')
        out[f"throbber-{i + 1:04d}"] = svg(S, S, body, defs)
    # Disk unlock dialog: entry field, bullets, lock, caps lock, keyboard.
    out["entry"] = svg(300, 44, f'<rect x="1" y="1" width="298" height="42" rx="12" fill="{t["surface"]}" '
                                f'stroke="{a1}" stroke-opacity=".75" stroke-width="2"/>')
    out["bullet"] = svg(12, 12, f'<circle cx="6" cy="6" r="5" fill="{t["text"]}"/>')
    out["lock"] = svg(28, 28, f'<g fill="none" stroke="{t["text"]}" stroke-width="2" stroke-linecap="round">'
                              f'<rect x="5" y="12" width="18" height="13" rx="3"/><path d="M9 12V8.5a5 5 0 0 1 10 0V12"/>'
                              f'</g><circle cx="14" cy="18.5" r="1.8" fill="{t["text"]}"/>')
    out["capslock"] = svg(28, 28, f'<g fill="none" stroke="{t["warning"]}" stroke-width="2" stroke-linejoin="round">'
                                  f'<path d="M14 4 5 13h5v6h8v-6h5Z"/><path d="M10 23h8"/></g>')
    out["keyboard"] = svg(28, 28, f'<g fill="none" stroke="{t["muted"]}" stroke-width="1.8" stroke-linecap="round">'
                                  f'<rect x="3" y="7" width="22" height="14" rx="3"/>'
                                  f'<path d="M7 11h1M11 11h1M15 11h1M19 11h1M7 15h1M19 15h1M11 15h6"/></g>')
    return {f"plymouth/{k}": val for k, val in out.items()}


def plymouth_conf(vname: str, v: dict) -> str:
    t = qa.theme(v["theme"])
    pid = "quorate" if vname == "consumer" else "quorate-dod"
    name = "Quorate" if vname == "consumer" else "Quorate DOD"
    bg = t["bg"].lstrip("#").lower()
    font = "Inter" if vname == "consumer" else "Noto Sans"     # EL has no Inter package (DOD runs on EL)
    mono = "JetBrains Mono" if vname == "consumer" else "Noto Sans Mono"
    return f"""[Plymouth Theme]
Name={name}
Description=The Quorate mark with an orbit turning around it, on {t['_name']} ({'dark' if 'dark' in v['theme'] else 'light'}).
ModuleName=two-step

[two-step]
Font={font} 12
TitleFont={font} Light 26
MonospaceFont={mono} 11
ImageDir=/usr/share/plymouth/themes/{pid}
DialogHorizontalAlignment=.5
DialogVerticalAlignment=.78
TitleHorizontalAlignment=.5
TitleVerticalAlignment=.80
HorizontalAlignment=.5
VerticalAlignment=.45
WatermarkHorizontalAlignment=.5
WatermarkVerticalAlignment=.45
Transition=none
TransitionDuration=0.0
BackgroundStartColor=0x{bg}
BackgroundEndColor=0x{bg}
ProgressBarBackgroundColor=0x{t['surface_2'].lstrip('#').lower()}
ProgressBarForegroundColor=0x{t['accent'].lstrip('#').lower()}
DialogClearsFirmwareBackground=true
MessageBelowAnimation=true

[boot-up]
UseEndAnimation=false
UseFirmwareBackground=false

[shutdown]
UseEndAnimation=false
UseFirmwareBackground=false

[reboot]
UseEndAnimation=false
UseFirmwareBackground=false

[updates]
SuppressMessages=true
ProgressBarShowPercentComplete=true
UseProgressBar=true
Title=Installing updates
SubTitle=Keep the computer on. It restarts by itself when this is done.

[system-upgrade]
SuppressMessages=true
ProgressBarShowPercentComplete=true
UseProgressBar=true
Title=Upgrading Quorate
SubTitle=Keep the computer on. It restarts by itself when this is done.

[firmware-upgrade]
SuppressMessages=true
ProgressBarShowPercentComplete=true
UseProgressBar=true
Title=Updating firmware
SubTitle=Keep the computer on. It restarts by itself when this is done.

[system-reset]
SuppressMessages=true
ProgressBarShowPercentComplete=true
UseProgressBar=true
Title=Resetting the system
SubTitle=Keep the computer on.
"""


# ------------------------------------------------------------------------------------------------- logos
def logos(vname: str, v: dict) -> dict[str, str]:
    t = qa.theme(v["theme"])
    light = qa.theme("consumer-light" if vname == "consumer" else "dod-light")
    out = {}
    out["mark"] = svg(64, 64, mark(v, 64, 0, 0), comment="Quorate mark")
    # Lockups: white text (for dark backgrounds) and ink text (for light ones).
    body, w = lockup(v, 64, "#FFFFFF")
    out["lockup-white"] = svg(math.ceil(w), 64, body, comment="Quorate lockup, for dark backgrounds")
    body, w = lockup(v, 64, light["text"])
    out["lockup-ink"] = svg(math.ceil(w), 64, body, comment="Quorate lockup, for light backgrounds")
    # The installer's (GTK) sidebar and top bar backgrounds, the boot splash: Night with the ring.
    def field(w, h, ring=True, logo=False):
        defs = (f'<linearGradient id="b" x1="0" y1="0" x2="{w}" y2="{h}" gradientUnits="userSpaceOnUse">'
                f'<stop offset="0" stop-color="{qa.mix(t["bg"], t["accent"], 0.10)}"/>'
                f'<stop offset="1" stop-color="{t["bg"]}"/></linearGradient>')
        body = f'<rect width="{w}" height="{h}" fill="url(#b)"/>'
        if ring:
            r = min(w, h) * 0.9
            paint = t["accent"] if v["flat"] else "url(#r)"
            if not v["flat"]:
                defs += (f'<linearGradient id="r" x1="0" y1="0" x2="{w}" y2="{h}" gradientUnits="userSpaceOnUse">'
                         f'<stop offset="0" stop-color="{v["ring"][0]}"/><stop offset="1" stop-color="{v["ring"][1]}"/>'
                         "</linearGradient>")
            body += qa.ring_arcs(w * 0.95, h * 0.85, r, max(2, r * 0.04), paint, 'opacity=".22"')
        if logo:
            lh = min(h * 0.22, 56)
            lb, lw = lockup(v, lh, "#FFFFFF")
            body += f'<g transform="translate({(w - lw) / 2:.1f} {(h - lh) / 2:.1f})">{lb}</g>'
        return svg(w, h, body, defs)
    def splash(w, h):
        if v["flat"]:                       # DOD: sober, flat field
            return field(w, h, ring=False, logo=True)
        lh = round(h * 0.075)
        lb, lw = lockup(v, lh, "#FFFFFF")
        art = qa.wallpaper_svg(w, h, "dark")
        return art.replace("</svg>", f'<g transform="translate({w * 0.09:.1f} {(h - lh) / 2:.1f})">{lb}</g></svg>')
    out["sidebar-bg"] = field(300, 1080, ring=False)
    out["topbar-bg"] = field(1600, 120, ring=False)
    out["splash"] = splash(1024, 640)
    out["syslinux-splash"] = splash(640, 480)
    lb, lw = lockup(v, 40, "#FFFFFF")
    out["sidebar-logo"] = svg(math.ceil(lw), 40, lb)
    out["anaconda-header"] = svg(math.ceil(lw), 40, lb)
    lb, lw = lockup(v, 28, light["text"])          # the web installer's masthead is light (PatternFly default)
    out["webui-header-logo"] = svg(math.ceil(lw), 28, lb)
    # "Powered by Quorate" (the nginx / httpd test page badge).
    pw, ph = 176, 62
    lb, lw = lockup(v, 30, light["text"])
    body = (f'<rect x="1" y="1" width="{pw - 2}" height="{ph - 2}" rx="12" fill="#FFFFFF" stroke="{light["border"]}"/>'
            f'<text x="{pw / 2}" y="16" text-anchor="middle" font-family="Inter, sans-serif" font-size="9" '
            f'fill="{light["muted"]}" letter-spacing=".6">POWERED BY</text>'
            f'<g transform="translate({(pw - lw) / 2:.1f} 22)">{lb}</g>')
    out["poweredby"] = svg(pw, ph, body)
    return {f"logos/{k}": val for k, val in out.items()}


# ------------------------------------------------------------------------------------------------- GRUB (opt-in)
def grub() -> dict[str, str]:
    t = qa.theme("consumer-dark")
    out = {}
    out["background"] = qa.wallpaper_svg(1920, 1080, "dark")
    out["select_c"] = svg(8, 40, f'<rect width="8" height="40" fill="{t["accent"]}" fill-opacity=".30"/>')
    out["select_w"] = svg(8, 40, f'<path d="M8 0H6a6 6 0 0 0-6 6v28a6 6 0 0 0 6 6h2Z" fill="{t["accent"]}" fill-opacity=".30"/>')
    out["select_e"] = svg(8, 40, f'<path d="M0 0h2a6 6 0 0 1 6 6v28a6 6 0 0 1-6 6H0Z" fill="{t["accent"]}" fill-opacity=".30"/>')
    lb, lw = lockup(VARIANTS["consumer"], 48, "#FFFFFF")
    out["logo"] = svg(math.ceil(lw), 48, lb)
    return {f"grub/{k}": val for k, val in out.items()}


# ------------------------------------------------------------------------------------------------- outputs
# (svg relative to src/boot/art, png path relative to the install root, width, height) for the RPM build.
def render_list() -> list[tuple[str, str, int, int]]:
    rows = []
    for vname in VARIANTS:
        base = f"{vname}"
        pid = "quorate" if vname == "consumer" else "quorate-dod"
        P = f"/usr/share/plymouth/themes/{pid}"
        rows.append((f"{base}/plymouth/watermark.svg", f"{P}/watermark.png", 360, 460))
        for i in range(36):
            rows.append((f"{base}/plymouth/throbber-{i + 1:04d}.svg", f"{P}/throbber-{i + 1:04d}.png", 200, 200))
        for n, w, h in (("entry", 300, 44), ("bullet", 12, 12), ("lock", 28, 28), ("capslock", 28, 28),
                        ("keyboard", 28, 28)):
            rows.append((f"{base}/plymouth/{n}.svg", f"{P}/{n}.png", w, h))
        # logos (installed by quorate-logos or quorate-logos-dod; same paths, the packages conflict)
        L = ""                     # quorate-logos and quorate-logos-dod install the same paths (they conflict)
        rows += [
            (f"{base}/logos/mark.svg", f"{L}/usr/share/icons/hicolor/scalable/apps/quorate.svg", 0, 0),
            (f"{base}/logos/lockup-white.svg", f"{L}/usr/share/pixmaps/system-logo-white.png", 0, 128),
            (f"{base}/logos/lockup-ink.svg", f"{L}/usr/share/pixmaps/fedora-logo.png", 0, 128),
            (f"{base}/logos/lockup-ink.svg", f"{L}/usr/share/pixmaps/fedora-logo-small.png", 0, 48),
            (f"{base}/logos/lockup-white.svg", f"{L}/usr/share/pixmaps/fedora_whitelogo_med.png", 0, 96),
            (f"{base}/logos/lockup-ink.svg", f"{L}/usr/share/pixmaps/fedora_logo_med.png", 0, 96),
            (f"{base}/logos/lockup-white.svg", f"{L}/usr/share/pixmaps/fedora-gdm-logo.png", 0, 64),
            (f"{base}/logos/mark.svg", f"{L}/usr/share/pixmaps/fedora-logo-sprite.png", 256, 256),
            (f"{base}/logos/mark.svg", f"{L}/etc/favicon.png", 64, 64),
            (f"{base}/logos/mark.svg", f"{L}/usr/share/plymouth/themes/spinner/watermark.png", 96, 96),
            (f"{base}/logos/mark.svg", f"{L}/usr/share/pixmaps/bootloader/bootlogo_128.png", 128, 128),
            (f"{base}/logos/mark.svg", f"{L}/usr/share/pixmaps/bootloader/bootlogo_256.png", 256, 256),
            (f"{base}/logos/sidebar-bg.svg", f"{L}/usr/share/anaconda/pixmaps/sidebar-bg.png", 300, 1080),
            (f"{base}/logos/topbar-bg.svg", f"{L}/usr/share/anaconda/pixmaps/topbar-bg.png", 1600, 120),
            (f"{base}/logos/sidebar-logo.svg", f"{L}/usr/share/anaconda/pixmaps/sidebar-logo.png", 0, 80),
            (f"{base}/logos/anaconda-header.svg", f"{L}/usr/share/anaconda/pixmaps/anaconda_header.png", 0, 80),
            (f"{base}/logos/splash.svg", f"{L}/usr/share/anaconda/pixmaps/splash.png", 1024, 640),
            (f"{base}/logos/splash.svg", f"{L}/usr/share/anaconda/boot/splash.png", 1024, 640),
            (f"{base}/logos/syslinux-splash.svg", f"{L}/usr/share/anaconda/boot/syslinux-splash.png", 640, 480),
            (f"{base}/logos/webui-header-logo.svg", f"{L}/usr/share/anaconda/pixmaps/webui-header-logo.png", 0, 56),
            (f"{base}/logos/mark.svg", f"{L}/usr/share/anaconda/pixmaps/progress_first.png", 64, 64),
            (f"{base}/logos/poweredby.svg", "/usr/share/pixmaps/poweredby.png", 176, 62),
        ]
        for size in (16, 22, 24, 32, 36, 48, 64, 96, 128, 256, 512):
            rows.append((f"{base}/logos/mark.svg", f"{L}/usr/share/icons/hicolor/{size}x{size}/apps/quorate.png", size, size))
            rows.append((f"{base}/logos/mark.svg", f"{L}/usr/share/icons/hicolor/{size}x{size}/apps/fedora-logo-icon.png", size, size))
            rows.append((f"{base}/logos/mark.svg", f"{L}/usr/share/icons/hicolor/{size}x{size}/places/start-here.png", size, size))
    G = "/usr/share/grub/themes/quorate"
    rows += [("grub/background.svg", f"{G}/background.png", 1920, 1080), ("grub/logo.svg", f"{G}/logo.png", 0, 48),
             ("grub/select_c.svg", f"{G}/select_c.png", 8, 40), ("grub/select_w.svg", f"{G}/select_w.png", 8, 40),
             ("grub/select_e.svg", f"{G}/select_e.png", 8, 40)]
    return rows


def outputs() -> dict[str, str]:
    out = {}
    for vname, v in VARIANTS.items():
        for k, s in plymouth(vname, v).items():
            out[f"art/{vname}/{k}.svg"] = s
        for k, s in logos(vname, v).items():
            out[f"art/{vname}/{k}.svg"] = s
        pid = "quorate" if vname == "consumer" else "quorate-dod"
        out[f"plymouth/{pid}/{pid}.plymouth"] = plymouth_conf(vname, v)
    for k, s in grub().items():
        out[f"art/{k}.svg"] = s
    # Installer style sheets: the consumer ones are the templates; DOD swaps in the Quorate Field colours.
    web = (HERE / "templates/webui.css").read_text()
    gtk = (HERE / "templates/anaconda-gtk.css").read_text()
    out["art/consumer/anaconda/webui.css"] = web
    out["art/consumer/anaconda/quorate.css"] = gtk
    dod = qa.theme("dod-dark")
    dod_web = (web.replace("#9D85FF", "#8DB0F5").replace("#6A4BF5", "#2F6BD8").replace("#5233E0", "#2557B5")
               .replace("#B7A6FF", "#A9C3F7").replace("#7C5CFF 0%, #22D3EE 100%", "#5B8DEF 0%, #8FA3B8 100%")
               .replace("#141924", dod["surface"]).replace("#0B0E14", dod["bg"])
               .replace("Quorate Night / Day accents", "Quorate Field accents (DOD)"))
    out["art/dod/anaconda/webui.css"] = dod_web
    out["art/dod/anaconda/quorate.css"] = gtk.replace("#0B0E14", dod["bg"])
    out["render.list"] = ("# svg (under src/boot/art; consumer/ and grub/ rows: quorate-logos.spec, dod/ rows: quorate-logos-dod.spec)"
                          "\n# install path, width, height (0 = from the other side and the aspect ratio; 0 0 and .svg: copied)."
                          "\n# Generated by src/boot/tools/gen_boot.py.\n"
                          + "".join(f"{a} {b} {w} {h}\n" for a, b, w, h in render_list()))
    return out


def write(rel: str, text: str) -> None:
    p = HERE / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists() or p.read_text() != text:
        p.write_text(text)
        print("wrote", p.relative_to(ROOT))


def dod_spec() -> str:
    """rpms/quorate-logos-dod.spec: the template with the DOD variant switched on."""
    tpl = (ROOT / "rpms/quorate-logos.spec").read_text()
    assert "\n%global variant consumer\n" in tpl
    return tpl.replace("\n%global variant consumer\n", "\n%global variant dod\n", 1)


if __name__ == "__main__":
    for rel, text in outputs().items():
        write(rel, text)
    target = ROOT / "rpms/quorate-logos-dod.spec"
    if not target.exists() or target.read_text() != dod_spec():
        target.write_text(dod_spec())
        print("wrote rpms/quorate-logos-dod.spec")
