#!/usr/bin/python3
"""Make the CSS variables (and a JS copy) from src/brand/tokens.json, the one source of Quorate's look.

  python3 src/brand/build-tokens.py           write every output below
  python3 src/brand/build-tokens.py --check   exit 1 if an output is out of date (the tests run this)

Outputs (all generated, never edit them by hand):
  src/brand/tokens.css                            variables for any web surface
  src/cockpit/quorate/tokens.css                  the Control Center's copy (Cockpit serves only package files)
  src/cockpit/quorate/ui/tokens.js                the same data as an ES module (edition names, classification colors)
  src/cockpit/branding/quorate/quorate-tokens.css the Cockpit login page's copy
  src/cockpit/branding/quorate/quorate-tokens-dod.css   Quorate Field's colors as the login page's defaults (DOD)
and copies the brand assets the Control Center and the login page serve (ASSETS below; Cockpit serves only files
inside its own folders). Make the assets themselves with src/brand/tools/*.py.

Variables are --q-<name> with "_" turned into "-": --q-surface-2, --q-radius-lg, --q-space-4, --q-font-ui ...
Each theme is a [data-theme="<id>"] block; consumer-dark is also the :root default.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BRAND = Path(__file__).resolve().parent
ROOT = BRAND.parent.parent
SOURCE = BRAND / "tokens.json"
CSS_OUTPUTS = [
    BRAND / "tokens.css",
    ROOT / "src/cockpit/quorate/tokens.css",
    ROOT / "src/cockpit/branding/quorate/quorate-tokens.css",
]
JS_OUTPUT = ROOT / "src/cockpit/quorate/ui/tokens.js"
DOD_LOGIN = ROOT / "src/cockpit/branding/quorate/quorate-tokens-dod.css"
QUORATE_DIR = ROOT / "src/cockpit/quorate"
BRANDING_DIR = ROOT / "src/cockpit/branding"
ASSETS = {
    BRAND / "icons/quorate-32.png": [QUORATE_DIR / "brand/quorate-32.png"],
    BRAND / "icons/quorate-dod-32.png": [QUORATE_DIR / "brand/quorate-dod-32.png"],
    BRAND / "icons/quorate-lockup.png": [BRANDING_DIR / "quorate/logo.png"],
    BRAND / "icons/quorate-lockup-dod.png": [BRANDING_DIR / "quorate/logo-dod.png"],
    BRAND / "icons/quorate.ico": [BRANDING_DIR / "quorate/favicon.ico"],
    BRAND / "icons/quorate-app-180.png": [BRANDING_DIR / "quorate/apple-touch-icon.png"],
    BRAND / "icons/quorate-dod.ico": [BRANDING_DIR / f"quorate-{e}/favicon.ico" for e in ("dod-server", "dod-desktop")],
    BRAND / "icons/quorate-dod-app-180.png": [BRANDING_DIR / f"quorate-{e}/apple-touch-icon.png"
                                              for e in ("dod-server", "dod-desktop")],
    QUORATE_DIR / "vendor/fonts/inter-latin.woff2": [BRANDING_DIR / "quorate/fonts/inter-latin.woff2"],
    QUORATE_DIR / "vendor/licenses/Inter-OFL.txt": [BRANDING_DIR / "quorate/fonts/Inter-OFL.txt"],
}
DEFAULT_THEME = "consumer-dark"
HEADER = "/* Generated from src/brand/tokens.json by src/brand/build-tokens.py - do not edit. */\n"


def var(name: str) -> str:
    return "--q-" + name.replace("_", "-")


def block(selector: str, values: dict[str, str]) -> str:
    lines = [f"{selector} {{"]
    lines += [f"  {k}: {v};" for k, v in values.items()]
    lines.append("}")
    return "\n".join(lines)


def css(tokens: dict) -> str:
    font = tokens["font"]
    common: dict[str, str] = {
        var("font_ui"): font["ui"],
        var("font_mono"): font["mono"],
        var("weight_display"): str(font["display_weight"]),
        var("weight_body"): str(font["body_weight"]),
    }
    for k, v in font.get("size", {}).items():
        common[var(f"text_{k}")] = v
    for k, v in font.get("line", {}).items():
        common[var(f"leading_{k}")] = v
    for group, prefix in (("radius", "radius"), ("space", "space"), ("layout", "layout")):
        for k, v in tokens.get(group, {}).items():
            common[var(f"{prefix}_{k}")] = v
    motion = tokens["motion"]
    for k, v in motion.items():
        common[var("ease" if k == "ease" else f"motion_{k}")] = v
    for level, colors in tokens["classification"].items():
        if level.startswith("_"):
            continue
        common[var(f"class_{level.lower()}_bg")] = colors["bg"]
        common[var(f"class_{level.lower()}_fg")] = colors["fg"]

    parts = [HEADER.rstrip(), block(":root", common)]
    for theme_id, theme in tokens["themes"].items():
        values = {var(k): v for k, v in theme.items() if not k.startswith("_") and k != "scheme"}
        values["color-scheme"] = theme.get("scheme", "dark" if theme_id.endswith("dark") else "light")
        selector = f'[data-theme="{theme_id}"]'
        if theme_id == DEFAULT_THEME:
            selector = f":root,\n{selector}"
        parts.append(f"/* {theme.get('_name', theme_id)} */\n" + block(selector, values))
    return "\n\n".join(parts) + "\n"


def dod_login_css(tokens: dict) -> str:
    theme = tokens["themes"]["dod-dark"]
    values = {var(k): v for k, v in theme.items() if not k.startswith("_") and k != "scheme"}
    return HEADER + block("html:root,\nhtml.pf-v6-theme-dark", values) + "\n"


def classification_css(level: str, colors: dict, default: bool = False) -> str:
    what = (f"Default classification strips on the login page ({level}: over-marked, the safe side) until the "
            "compliance module sets the level."
            if default else f"Classification strips on the login page: {level}.")
    return (HEADER + f"/* {what} Quorate offers only UNCLASSIFIED and CUI (not accredited for classified information).\n"
            " * The compliance module copies the chosen level's file to /etc/cockpit/branding/quorate-classification.css,\n"
            " * which Cockpit finds before /usr/share/cockpit/branding. */\n"
            "body.login-pf::before, body.login-pf::after {\n"
            f'  content: "{level}";\n  background: {colors["bg"]};\n  color: {colors["fg"]};\n}}\n')


def js(tokens: dict) -> str:
    data = json.dumps(tokens, indent=1, ensure_ascii=False)
    return HEADER + f"const tokens = {data};\nexport default tokens;\n"


def outputs() -> dict[Path, bytes]:
    tokens = json.loads(SOURCE.read_text())
    text = css(tokens).encode()
    out = {path: text for path in CSS_OUTPUTS}
    out[JS_OUTPUT] = js(tokens).encode()
    out[DOD_LOGIN] = dod_login_css(tokens).encode()
    for level, colors in tokens["classification"].items():
        if not level.startswith("_"):
            out[BRANDING_DIR / f"quorate/quorate-classification-{level}.css"] = classification_css(level, colors).encode()
    out[BRANDING_DIR / "quorate/quorate-classification.css"] = classification_css(
        "CUI", tokens["classification"]["CUI"], default=True).encode()
    for src, targets in ASSETS.items():
        for t in targets:
            out[t] = src.read_bytes()
    return out


def main(argv: list[str]) -> int:
    check = "--check" in argv
    stale = []
    for path, text in outputs().items():
        current = path.read_bytes() if path.exists() else None
        if current == text:
            continue
        if check:
            stale.append(str(path.relative_to(ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text)
            print(f"wrote {path.relative_to(ROOT)}")
    if stale:
        print("out of date (run src/brand/build-tokens.py): " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
