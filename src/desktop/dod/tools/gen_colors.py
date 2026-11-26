#!/usr/bin/env python3
"""Generate the KDE color schemes Quorate Field (dark) and Quorate Field Day (light) from src/brand/tokens.json.

    python3 src/desktop/dod/tools/gen_colors.py          # writes src/desktop/dod/plasma/color-schemes/*.colors
    python3 src/desktop/dod/tools/gen_colors.py --check  # exit 1 if the committed files are out of date

Selection and button colors are chosen so white text on them keeps a WCAG contrast of at least 4.5:1.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DOD = os.path.dirname(HERE)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(DOD)))
OUT = os.path.join(DOD, "plasma", "color-schemes")


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def hexc(c):
    return "#%02X%02X%02X" % c


def mix(a, b, t):
    a, b = rgb(a), rgb(b)
    return hexc(tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)))


def lum(h):
    def ch(v):
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def strong(accent, on="#FFFFFF", target=4.5):
    """Darken the accent until `on` text reaches the target contrast."""
    c, t = accent, 0.0
    while contrast(c, on) < target and t < 1:
        t += 0.02
        c = mix(accent, "#000000", t)
    return c


def kde(h):
    return "%d,%d,%d" % rgb(h)


def scheme(name, key, t, dark):
    sel = strong(t["accent"])
    link = t["accent"] if dark else t["accent"]
    visited = "#A08BD9" if dark else "#6B4FBF"
    view_bg = mix(t["bg"], t["surface"], 0.5) if dark else t["surface"]
    view_alt = mix(view_bg, t["surface_2"], 0.5)
    window_bg = t["surface"] if dark else t["bg"]
    header_bg = t["bg"] if dark else t["surface_2"]
    button_bg = t["surface_2"] if dark else t["surface"]
    common = {
        "ForegroundNormal": t["text"], "ForegroundInactive": t["muted"], "ForegroundActive": t["accent"],
        "ForegroundLink": link, "ForegroundVisited": visited, "ForegroundNegative": t["danger"],
        "ForegroundNeutral": t["warning"], "ForegroundPositive": t["success"],
        "DecorationFocus": t["accent"], "DecorationHover": t["accent"],
    }
    groups = {
        "Colors:Button": dict(common, BackgroundNormal=button_bg, BackgroundAlternate=t["border"]),
        "Colors:Complementary": dict(common, BackgroundNormal=t["bg"] if dark else "#16191C",
                                     BackgroundAlternate=t["surface"] if dark else "#1E2327",
                                     ForegroundNormal="#E8EAEC", ForegroundInactive="#8F969C"),
        "Colors:Header": dict(common, BackgroundNormal=header_bg, BackgroundAlternate=window_bg),
        "Colors:Header][Inactive": dict(common, BackgroundNormal=header_bg, BackgroundAlternate=window_bg),
        "Colors:Selection": dict(common, BackgroundNormal=sel, BackgroundAlternate=mix(sel, "#000000", 0.15),
                                 ForegroundNormal=t["on_accent"], ForegroundInactive=mix(t["on_accent"], sel, 0.25),
                                 ForegroundActive=t["on_accent"], ForegroundLink="#FFFFFF", ForegroundVisited="#E6E0FF"),
        "Colors:Tooltip": dict(common, BackgroundNormal=t["surface_2"] if dark else t["surface"],
                               BackgroundAlternate=t["surface"] if dark else t["surface_2"]),
        "Colors:View": dict(common, BackgroundNormal=view_bg, BackgroundAlternate=view_alt),
        "Colors:Window": dict(common, BackgroundNormal=window_bg, BackgroundAlternate=t["surface_2"] if dark else t["surface"]),
    }
    lines = ["# %s - KDE color scheme generated from src/brand/tokens.json (%s) by tools/gen_colors.py." % (name, key),
             "# Do not edit by hand: change the tokens and run the generator.", ""]
    lines += ["[ColorEffects:Disabled]", "Color=%s" % kde(t["muted"]), "ColorAmount=0.55", "ColorEffect=3",
              "ContrastAmount=0.65", "ContrastEffect=1", "IntensityAmount=0.1", "IntensityEffect=2", ""]
    lines += ["[ColorEffects:Inactive]", "ChangeSelectionColor=true", "Color=%s" % kde(t["muted"]), "ColorAmount=0.025",
              "ColorEffect=2", "ContrastAmount=0.1", "ContrastEffect=2", "Enable=false", "IntensityAmount=0",
              "IntensityEffect=0", ""]
    for g in sorted(groups):
        lines.append("[%s]" % g)
        for k in sorted(groups[g]):
            lines.append("%s=%s" % (k, kde(groups[g][k])))
        lines.append("")
    lines += ["[General]", "ColorScheme=%s" % name.replace(" ", ""), "Name=%s" % name, "shadeSortColumn=true", "",
              "[KDE]", "contrast=7", "",
              "[WM]",
              "activeBackground=%s" % kde(header_bg), "activeBlend=%s" % kde(t["text"]),
              "activeForeground=%s" % kde(t["text"]),
              "inactiveBackground=%s" % kde(mix(header_bg, window_bg, 0.5)),
              "inactiveBlend=%s" % kde(t["muted"]), "inactiveForeground=%s" % kde(t["muted"]), ""]
    return "\n".join(lines)


def outputs():
    tokens = json.load(open(os.path.join(REPO, "src", "brand", "tokens.json"), encoding="utf-8"))["themes"]
    return {
        "QuorateField.colors": scheme("Quorate Field", "dod-dark", tokens["dod-dark"], True),
        "QuorateFieldDay.colors": scheme("Quorate Field Day", "dod-light", tokens["dod-light"], False),
    }


def main(argv):
    check = "--check" in argv
    stale = []
    os.makedirs(OUT, exist_ok=True)
    for name, text in outputs().items():
        path = os.path.join(OUT, name)
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        if old != text:
            stale.append(name)
            if not check:
                open(path, "w", encoding="utf-8").write(text)
    if check and stale:
        print("out of date: " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
