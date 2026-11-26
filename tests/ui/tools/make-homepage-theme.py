#!/usr/bin/python3
"""Make Quorate's look for the Homepage dashboard (gethomepage) from the brand tokens: writes
src/stacks/core/homepage-theme/{quorate.css, quorate-dod.css, icons.css}. U4. Run it after a token or icon change:

  python3 tests/ui/tools/make-homepage-theme.py [--check]

* quorate.css      Quorate Night (dark) and Quorate Day (light, Homepage's own light/dark switch), glass cards
* quorate-dod.css  Quorate Field: flat, high contrast, and the classification strips (CUI by default; the stacks module
                   swaps the level in when it writes custom.css)
* icons.css        every app of src/stacks as a tinted tile with its Lucide icon (the same icon and hue as the
                   Control Center's launcher), drawn from data: URIs so it works offline

The stacks module joins the edition's css and icons.css into Homepage's custom.css (quorate.stacks.homepage_theme).
Homepage's DOM (v2): li#<id>.service > .service-card > .service-title > a.service-title-text > .service-name.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "src/stacks/core/homepage-theme"
TOKENS = json.loads((ROOT / "src/brand/tokens.json").read_text())


def js_object(path: Path, name: str) -> dict:
    text = path.read_text()
    m = re.search(rf"export const {name} = (\{{.*?\}});\s*$", text, re.S | re.M)
    return json.loads(m.group(1)) if m else {}


def lucide() -> dict:
    icons = js_object(ROOT / "src/cockpit/quorate/ui/icons-data.js", "ICONS")
    icons.update(js_object(ROOT / "src/cockpit/quorate/ui/icons-dash.js", "DASH_ICONS"))
    return icons


def app_icons() -> dict:
    text = (ROOT / "src/cockpit/quorate/ui/apps.js").read_text()
    body = re.search(r"APP_ICONS = \{(.*?)\};", text, re.S).group(1)
    return {k.strip('"'): v for k, v in re.findall(r'("[^"]+"|[\w-]+):\s*"([^"]+)"', body)}


def app_hue(name: str) -> int:
    """The Control Center's appHue (ui/apps.js): the same app has the same color everywhere."""
    h = 7
    for c in name:
        h = (h * 31 + ord(c)) % 9973
    return 180 + (h % 120)


def svg_uri(shapes: list, stroke: str = "#ffffff") -> str:
    parts = []
    for tag, attrs in shapes:
        a = " ".join(f'{k}="{v}"' for k, v in attrs.items() if k != "key")
        parts.append(f"<{tag} {a}/>")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
           f'stroke="{stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{"".join(parts)}</svg>')
    return "data:image/svg+xml," + quote(svg.replace('"', "'"), safe=" =:/,'")


def mark_uri(dod: bool) -> str:
    svg = (ROOT / "src/brand" / ("quorate-mark-dod.svg" if dod else "quorate-mark.svg")).read_text()
    svg = re.sub(r"<title[^>]*>.*?</title>|<!--.*?-->", "", svg, flags=re.S)
    svg = re.sub(r'\s(role|aria-labelledby)="[^"]*"', "", svg)
    svg = re.sub(r"\s+", " ", svg).replace("> <", "><").strip()
    return "data:image/svg+xml," + quote(svg.replace('"', "'"), safe=" =:/,'()")


def rgb(hexcolor: str) -> str:
    h = hexcolor.lstrip("#")
    return " ".join(str(int(h[i:i + 2], 16)) for i in (0, 2, 4))


def palette(t: dict) -> str:
    """Homepage colors everything from --color-50 ... --color-900 (Tailwind 'theme' palette): map them to the tokens."""
    dark = t["scheme"] == "dark"
    steps = {
        "50": "#F6F7FB", "100": t["text"] if dark else "#EEF1F7", "200": "#C9CFDB" if dark else "#DCE1EB",
        "300": "#A7AFBF" if dark else "#B8C0CE", "400": t["muted"], "500": t["border_strong"], "600": "#3B4459" if dark else "#5B6478",
        "700": t["border"] if dark else "#3A4253", "800": t["surface_2"] if dark else "#1C2333", "900": t["bg"] if dark else "#141924",
    }
    return "; ".join(f"--color-{k}: {rgb(v)}" for k, v in steps.items())


BASE = """/* quorate-theme {name} (U4). Made by Quorate Setup from src/stacks/core/homepage-theme; renewed on every Apply while this
   first line is here. Delete the first line to keep your own changes. */
:root {{ --q-font: Inter, "Inter Variable", system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif; }}
html, body, #__next {{ font-family: var(--q-font) !important; font-feature-settings: "cv11" 1, "ss03" 1; -webkit-font-smoothing: antialiased; }}
{dark_sel} {{ {dark_palette}; color-scheme: dark; --q-bg: {d_bg}; --q-surface: {d_surface}; --q-surface-2: {d_surface2}; --q-border: {d_border};
  --q-border-strong: {d_border_strong}; --q-text: {d_text}; --q-muted: {d_muted}; --q-accent: {d_accent}; --q-accent-2: {d_accent2};
  --q-accent-text: {d_accent_text}; --q-grad: {d_grad}; --q-card: {d_card}; --q-shadow: {d_shadow}; --q-ambient: {d_ambient}; }}
{light_sel} {{ {light_palette}; color-scheme: light; --q-bg: {l_bg}; --q-surface: {l_surface}; --q-surface-2: {l_surface2}; --q-border: {l_border};
  --q-border-strong: {l_border_strong}; --q-text: {l_text}; --q-muted: {l_muted}; --q-accent: {l_accent}; --q-accent-2: {l_accent2};
  --q-accent-text: {l_accent_text}; --q-grad: {l_grad}; --q-card: {l_card}; --q-shadow: {l_shadow}; --q-ambient: {l_ambient}; }}

html, body {{ background: var(--q-bg) !important; color: var(--q-text); }}
#page_wrapper {{ background: var(--q-ambient), var(--q-bg) !important; background-attachment: fixed !important; }}
#page_wrapper > div[style], #background {{ display: none; }}
#inner_wrapper > div {{ max-width: 1240px; margin-inline: auto; padding-inline: 12px; }}

/* header: the Quorate mark and name before the system meters */
#information-widgets {{ flex-wrap: nowrap !important; align-items: center; margin: 28px 16px 10px !important; padding: 12px 16px 12px 18px; border-radius: {r_card};
  background: var(--q-card); border: 1px solid var(--q-border); box-shadow: var(--q-shadow); }}
#information-widgets::before {{ content: "{brand}"; display: flex; align-items: center; gap: 10px; flex: none; margin-right: 26px;
  padding-left: 40px; min-height: 30px; font-size: 19px; font-weight: 680; letter-spacing: -0.02em; color: var(--q-text);
  background: url("{mark}") left center / 30px 30px no-repeat; }}
#information-widgets > .widgets-wrap {{ width: auto !important; flex: 1; min-width: 0; }}
.information-widget-resource, .information-widget-resource * {{ color: var(--q-muted) !important; }}
.information-widget-resource svg {{ color: var(--q-accent-text) !important; }}
.information-widget-resource .resource-value {{ color: var(--q-text) !important; font-weight: 600; }}
.resource-usage {{ background: color-mix(in srgb, var(--q-text) 10%, transparent) !important; height: 5px !important; }}
.resource-usage > div {{ background: var(--q-grad) !important; height: 5px !important; }}
.information-widget-datetime span {{ color: var(--q-text) !important; font-weight: 640; letter-spacing: -0.01em; }}

/* groups and services */
.services-group {{ padding: 10px 8px 0 !important; margin-top: 8px; }}
.service-group-name {{ font-size: 12px !important; font-weight: 650 !important; letter-spacing: 0.08em; text-transform: uppercase; color: var(--q-muted) !important; }}
.services-group > button svg {{ color: var(--q-muted) !important; }}
.services-list {{ gap: 10px !important; margin-top: 10px !important; }}
.service-card {{ margin-bottom: 0 !important; padding: 12px 14px 12px 12px !important; border-radius: {r_card} !important; background: var(--q-card) !important;
  border: 1px solid var(--q-border); box-shadow: var(--q-shadow) !important; color: var(--q-text) !important;
  transition: border-color 120ms, transform 200ms cubic-bezier(.2,.8,.2,1), box-shadow 200ms; }}
.service-card:hover {{ border-color: var(--q-border-strong); transform: translateY({lift}); }}
.service-title {{ align-items: center; gap: 12px; }}
.service-title::before {{ content: ""; flex: none; width: 40px; height: 40px; border-radius: 11px;
  background: var(--q-icon, url("{default_icon}")) center / 20px 20px no-repeat, {tile}; box-shadow: {tile_shadow}; }}
.service-title-text {{ min-width: 0; overflow: hidden; }}
.service-name {{ min-width: 0; overflow: hidden; padding: 0 !important; font-size: 14px !important; font-weight: 620; color: var(--q-text) !important; line-height: 1.3; }}
.service-description {{ margin-top: 2px; font-size: 12.5px !important; font-weight: 450 !important; color: var(--q-muted) !important;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.service-tags {{ top: 50% !important; transform: translateY(-50%); margin-right: 12px !important; }}
.docker-status, .ping-status, .site-monitor-status {{ border-radius: 99px !important; background: color-mix(in srgb, var(--q-text) 7%, transparent) !important; }}
.service-stats, .service-container-stats + div {{ color: var(--q-muted); }}
.service-block {{ border-radius: 8px !important; background: color-mix(in srgb, var(--q-text) 5%, transparent) !important; }}

/* footer: Quorate picks the colors, so the palette chooser goes; light/dark stays */
#footer #color, #footer #version, #footer .version {{ display: none !important; }}
#footer {{ padding-top: 20px !important; }}
#footer button, #footer svg {{ color: var(--q-muted) !important; }}
a:focus-visible, button:focus-visible {{ outline: 2px solid var(--q-accent-text); outline-offset: 2px; border-radius: 8px; }}
@media (max-width: 640px) {{
  #information-widgets {{ margin: 14px 10px 4px !important; padding: 10px 12px; }}
  #information-widgets {{ flex-wrap: wrap !important; }}
  #information-widgets::before {{ width: 100%; margin: 0 0 6px; }}
  .services-group {{ padding: 8px 4px 0 !important; }}
}}
@media (prefers-reduced-motion: reduce) {{ .service-card {{ transition: none; }} .service-card:hover {{ transform: none; }} }}
"""

DOD_EXTRA = """
/* Quorate Field: classification strips at the top and bottom of the dashboard (only UNCLASSIFIED or CUI; Quorate is not
   accredited for classified information). The level comes from /etc/quorate/classification.json when this file is written. */
:root {{ --q-level-bg: {level_bg}; --q-level-fg: {level_fg}; }}
body::before, body::after {{ content: "{level}"; position: fixed; left: 0; right: 0; z-index: 9999; height: 24px; display: flex; align-items: center;
  justify-content: center; font: 720 12px/1 var(--q-font); letter-spacing: 0.16em; background: var(--q-level-bg); color: var(--q-level-fg); }}
body::before {{ top: 0; }}
body::after {{ bottom: 0; }}
#page_wrapper {{ padding-block: 24px; }}
"""


def build() -> dict[str, str]:
    th = TOKENS["themes"]
    icons = lucide()
    out = {}
    for name, dod in (("quorate.css", False), ("quorate-dod.css", True)):
        d = th["dod-dark" if dod else "consumer-dark"]
        lt = th["dod-light" if dod else "consumer-light"]
        amb = lambda t: ("none" if dod else
                         f"radial-gradient(1100px 560px at 12% -8%, color-mix(in srgb, {t['accent']} {13 if t['scheme'] == 'dark' else 8}%, transparent), transparent 62%), "
                         f"radial-gradient(800px 460px at 96% -4%, color-mix(in srgb, {t['accent_2']} 7%, transparent), transparent 60%)")
        card = lambda t: t["surface"] if dod or t["scheme"] == "light" else f"color-mix(in srgb, {t['surface']} 88%, transparent)"
        css = BASE.format(
            name="Quorate Field" if dod else "Quorate Night and Day",
            dark_sel="html.dark, html.dark body", light_sel="html:not(.dark), html:not(.dark) body",
            dark_palette=palette(d), light_palette=palette(lt),
            d_bg=d["bg"], d_surface=d["surface"], d_surface2=d["surface_2"], d_border=d["border"], d_border_strong=d["border_strong"],
            d_text=d["text"], d_muted=d["muted"], d_accent=d["accent"], d_accent2=d["accent_2"], d_accent_text=d["accent_text"],
            d_grad=d["accent"] if dod else d["accent_gradient"], d_card=card(d), d_shadow="none" if dod else f"{d['shadow_sm']}, inset 0 1px 0 rgba(255,255,255,.035)",
            d_ambient=amb(d),
            l_bg=lt["bg"], l_surface=lt["surface"], l_surface2=lt["surface_2"], l_border=lt["border"], l_border_strong=lt["border_strong"],
            l_text=lt["text"], l_muted=lt["muted"], l_accent=lt["accent"], l_accent2=lt["accent_2"], l_accent_text=lt["accent_text"],
            l_grad=lt["accent"] if dod else lt["accent_gradient"], l_card=card(lt), l_shadow="none" if dod else lt["shadow_sm"],
            l_ambient=amb(lt),
            r_card=f"{TOKENS['radius']['md']}px" if dod else "14px", lift="0" if dod else "-2px",
            brand="Quorate DOD" if dod else "Quorate", mark=mark_uri(dod),
            default_icon=svg_uri(icons["app-window"], "#ffffff"),
            tile=(f"{th['dod-dark']['accent_strong']}" if dod else
                  "linear-gradient(145deg, hsl(var(--q-hue, 230) 62% 60%), hsl(calc(var(--q-hue, 230) + 28) 64% 42%))"),
            tile_shadow=("none" if dod else
                         "inset 0 1px 0 rgba(255,255,255,.22), 0 6px 14px -8px hsl(var(--q-hue, 230) 70% 50% / .7)"),
        )
        if dod:
            cls = TOKENS["classification"]["CUI"]
            css += DOD_EXTRA.format(level="CUI", level_bg=cls["bg"], level_fg=cls["fg"])
        out[name] = css
    # icons: every service of every stack, plus Cockpit
    names = {"Cockpit": "server-cog"}
    known = app_icons()
    for meta in sorted((ROOT / "src/stacks").glob("*/stack.json")):
        for svc in json.loads(meta.read_text()).get("services", []):
            n = svc["name"]
            icon = svc.get("icon") if svc.get("icon") in icons else known.get(n.lower())
            names[n] = icon or "app-window"
    lines = ["/* App icons for Homepage (U4): made by tests/ui/tools/make-homepage-theme.py from the Lucide icons (ISC) and",
             "   the Control Center's icon choices; ids come from quorate.stacks.homepage_id(). */"]
    for n in sorted(names, key=str.lower):
        sid = "q-" + re.sub(r"[^a-z0-9]", "", n.lower())
        lines.append(f'#{sid} {{ --q-hue: {app_hue(n)}; --q-icon: url("{svg_uri(icons[names[n]])}"); }}')
    out["icons.css"] = "\n".join(lines) + "\n"
    return out


def main(argv: list[str]) -> int:
    files = build()
    stale = []
    for name, text in files.items():
        path = OUT / name
        if "--check" in argv:
            if not path.is_file() or path.read_text() != text:
                stale.append(name)
            continue
        path.write_text(text)
        print(f"wrote {path.relative_to(ROOT)} ({len(text)} bytes)")
    if stale:
        print("out of date (run tests/ui/tools/make-homepage-theme.py):", ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
