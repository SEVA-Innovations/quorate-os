#!/usr/bin/python3
"""Check WCAG 2.2 AA contrast for every pair of tokens the Control Center and the login page put together.

  python3 src/brand/check-contrast.py        prints every pair, exits 1 if any fails

Text needs 4.5:1, UI boundaries and focus rings 3:1 (WCAG 1.4.3 and 1.4.11). Soft status backgrounds are the status
color mixed into the surface at the strength quorate.css uses (color-mix ... 14%), so badge text is checked on what
is really painted.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TOKENS = json.loads((Path(__file__).resolve().parent / "tokens.json").read_text())
SOFT = 0.14          # keep in step with --q-soft in quorate.css
TEXT, UI = 4.5, 3.0


def rgb(color: str) -> tuple[float, float, float]:
    color = color.strip()
    m = re.fullmatch(r"#([0-9a-fA-F]{6})", color)
    if not m:
        raise ValueError(f"not a #RRGGBB color: {color}")
    h = m.group(1)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def mix(fg: str, bg: str, amount: float) -> str:
    a, b = rgb(fg), rgb(bg)
    return "#" + "".join(f"{round((x * amount + y * (1 - amount)) * 255):02X}" for x, y in zip(a, b))


def luminance(color: str) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def pairs(theme: dict) -> list[tuple[str, str, str, str, float]]:
    """(label, fg, bg-label, bg, needed)"""
    out = []
    grounds = {k: theme[k] for k in ("bg", "surface", "surface_2")}
    for fg in ("text", "muted", "accent_text", "success_text", "warning_text", "danger_text", "info_text"):
        for name, bg in grounds.items():
            out.append((fg, theme[fg], name, bg, TEXT))
    out.append(("on_accent", theme["on_accent"], "accent_strong", theme["accent_strong"], TEXT))
    for status in ("accent", "success", "warning", "danger", "info"):
        text_key = "accent_text" if status == "accent" else f"{status}_text"
        for name in ("surface", "bg"):
            soft = mix(theme[status], grounds[name], SOFT)
            out.append((text_key, theme[text_key], f"{status} soft on {name}", soft, TEXT))
    for name in ("bg", "surface", "surface_2"):
        out.append(("border_strong", theme["border_strong"], name, grounds[name], UI))
        out.append(("focus", theme["focus"], name, grounds[name], UI))
    for status in ("success", "warning", "danger", "info"):
        out.append((f"{status} (icon/dot)", theme[status], "surface", theme["surface"], UI))
    return out


def main() -> int:
    failed = 0
    for theme_id, theme in TOKENS["themes"].items():
        print(f"== {theme_id} ({theme.get('_name', '')})")
        for label, fg, bg_label, bg, need in pairs(theme):
            r = ratio(fg, bg)
            ok = r >= need
            failed += not ok
            print(f"  {'ok  ' if ok else 'FAIL'} {r:5.2f} >= {need:.1f}  {label} {fg} on {bg_label} {bg}")
    print("== classification banners")
    for level, c in TOKENS["classification"].items():
        if level.startswith("_"):
            continue
        r = ratio(c["fg"], c["bg"])
        ok = r >= TEXT
        failed += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {r:5.2f} >= {TEXT:.1f}  {level} {c['fg']} on {c['bg']}")
    print("all pairs pass WCAG AA" if not failed else f"{failed} pair(s) fail")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
