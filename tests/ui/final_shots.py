#!/usr/bin/python3
"""U6's visual QA run: every Control Center page and its main dialogs, in every theme, at desktop and phone size,
from data the real engine made (tests/ui/final_world.py), then one contact sheet per theme.

  python3 tests/ui/final_shots.py [--out DIR] [--only consumer-dark,...] [--pages home,ai] [--viewports desktop]
                                  [--no-sheets] [--sheets-only]

Themes: consumer-dark, consumer-light (Quorate Server), dod-dark, dod-light (Quorate DOD Server). PNGs go to
/opt/quorate-dev/shots/quorate2/final/<theme>/<viewport>/NN-<page>[-<dialog>].png (never into the repository),
problems (console errors, CSP violations, a selector that was not there, sideways overflow on phones) to
final/report.txt, contact sheets to final/contact-<theme>.png. Uses U1's harness (Cockpit's CSP) with the areas'
fake-cockpit layers and tests/ui/harness/final-cockpit.js on top.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / "harness"))
sys.path.insert(0, str(HERE))
from serve import start  # noqa: E402

import final_world  # noqa: E402

THEMES = {
    "consumer-dark": ("consumer-server", "dark"), "consumer-light": ("consumer-server", "light"),
    "dod-dark": ("dod-server", "dark"), "dod-light": ("dod-server", "light"),
}
VIEWPORTS = {"desktop": (1440, 900, 1), "phone": (390, 844, 2)}
LAYERS = ["harness/fake-cockpit.js", "harness/dashboard-host.js", "identity-fake.js", "network-fake.js",
          "harness/ai-hardware-cockpit.js", "harness/final-cockpit.js"]
ALL_PAGES = ["home", "apps", "people", "devices", "logins", "vault", "files", "storage", "ai", "ai-hardware",
             "network", "compliance", "system", "wizard"]
if (ROOT / "src/cockpit/quorate/pages/directory.js").is_file():        # S8's directory page, once it lands
    ALL_PAGES.insert(ALL_PAGES.index("vault") + 1, "directory")
DOD_ONLY = {"compliance"}
PENDING = {"module": "network", "reason": "Network: this server now uses 192.168.1.20", "seconds_left": 104,
           "deadline": 0, "action": "confirm", "revert_action": "revert",
           "reach": ["https://192.168.1.20:9090/cockpit/@localhost/quorate/index.html#/home"]}


CONTRAST_JS = r"""() => {
  const parse = (c) => {
    if (!c) return null;
    let m = c.match(/rgba?\(([^)]+)\)/);
    if (m) { const p = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number); return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1]; }
    m = c.match(/color\(srgb ([^)]+)\)/);
    if (m) { const p = m[1].split(/[ \/]+/).filter(Boolean).map(Number); return [p[0] * 255, p[1] * 255, p[2] * 255, p.length > 3 ? p[3] : 1]; }
    return null;
  };
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const over = (top, bot) => { const a = top[3]; return [top[0] * a + bot[0] * (1 - a), top[1] * a + bot[1] * (1 - a), top[2] * a + bot[2] * (1 - a), 1]; };
  const bgOf = (el) => {
    const layers = [];
    for (let e = el; e; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.backgroundImage && cs.backgroundImage !== 'none') {
        // a glow or gradient (the page, a hero card): judge against the theme's own background under it
        if (e === el || e.matches('.q-btn, .q-badge, .q-pill')) return null;
        const base = parse(getComputedStyle(e).backgroundColor);
        const tok = getComputedStyle(document.documentElement).getPropertyValue('--q-bg').trim();
        const hex = tok.match(/^#([0-9a-f]{6})$/i);
        const under = base && base[3] >= 1 ? base : hex ? [parseInt(hex[1].slice(0, 2), 16), parseInt(hex[1].slice(2, 4), 16), parseInt(hex[1].slice(4), 16), 1] : null;
        if (!under) return null;
        layers.push(under);
        break;
      }
      if (parseFloat(cs.opacity) < 1) return null;
      const c = parse(cs.backgroundColor);
      if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; }
    }
    let out = [255, 255, 255, 1];
    if (layers.length && layers[layers.length - 1][3] >= 1) out = layers.pop();
    for (let i = layers.length - 1; i >= 0; i--) out = over(layers[i], out);
    return out;
  };
  const seen = new Set(); const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const t = walker.currentNode; const el = t.parentElement;
    if (!el || !t.textContent.trim() || seen.has(el)) continue;
    seen.add(el);
    const r = el.getBoundingClientRect(); if (!r.width || !r.height) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none' || el.closest('[aria-hidden="true"], .q-visually-hidden, [disabled], .is-disabled')) continue;
    let fg = parse(cs.color); const bg = bgOf(el); if (!fg || !bg) continue;
    if (fg[3] < 1) fg = over(fg, bg);
    const L1 = lum(fg), L2 = lum(bg); const ratio = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
    const size = parseFloat(cs.fontSize); const bold = parseInt(cs.fontWeight, 10) >= 700;
    const need = (size >= 24 || (bold && size >= 18.66)) ? 3 : 4.5;
    if (ratio < need - 0.05) {
      const cls = (el.className && typeof el.className === 'string') ? el.className.split(' ')[0] : el.tagName.toLowerCase();
      out.push(`${ratio.toFixed(2)} < ${need} "${t.textContent.trim().slice(0, 32)}" (${cls}, ${cs.color} on rgb(${bg.slice(0, 3).map(Math.round).join(',')}))`);
    }
  }
  return out;
}"""


def dialogs(page: str, dod: bool) -> list[tuple[str, list]]:
    """(name, steps) per dialog; a step is ("click", button text) | ("hash", "#/x") | ("wait", ms) | ("css", selector)."""
    d = {
        "home": [("notifications", [("css", ".q-notify__bell, [aria-label^='Notifications']")])],
        "people": [("add", [("click", "Add a person")])],
        "devices": [("add", [("click", "Add a device")])],
        "logins": [("add", [("click", "Add a login")])],
        "vault": [("add", [("click", "Add a device")])],
        "ai": [("add-model", [("click", "Add a model")]), ("new-key", [("css", ".ai-keys__head .q-btn")])],
        "ai-hardware": [("add-device", [("click", "Add an AI device")])],
        "system": [("restart", [("click", "Restart")])],
        "storage": [] if dod else [("add-drive", [("hash", "#/storage/add")])],
        "compliance": [("export", [("click", "Export report")])],
        "apps": [("cipher-code", [("click", "Show the setup code")])] if dod else [],
        "wizard": [("module", [("hash", "#/wizard/network")])],
    }
    return d.get(page, [])


class Run:
    def __init__(self, browser, base_url, world, theme, viewport, out, report):
        self.edition, self.mode = THEMES[theme]
        self.dod = self.edition.startswith("dod")
        w, h, dsf = VIEWPORTS[viewport]
        self.size = {"width": w, "height": h}
        self.ctx = browser.new_context(viewport=self.size, device_scale_factor=dsf, reduced_motion="reduce")
        fake = "\n".join((HERE / f).read_text() for f in LAYERS)
        self.ctx.route("**/cockpit/base1/cockpit.js",
                       lambda r: r.fulfill(status=200, content_type="text/javascript", body=fake))
        js = lambda body: (lambda r: r.fulfill(status=200, content_type="application/json", body=body))  # noqa: E731
        self.ctx.route(f"**/fixtures/status-{self.edition}.json", js(json.dumps(world["status"])))
        self.ctx.route(f"**/fixtures/schema-{self.edition}.json", js(json.dumps(world["schema"])))
        self.ctx.route(f"**/fixtures/summary-{self.edition}.json", js(json.dumps(world["summary"])))

        def stack_json(route):
            sid = route.request.url.split("/stacks/", 1)[1].split("/", 1)[0]
            p = ROOT / "src/stacks" / sid / "stack.json"
            route.fulfill(status=200, content_type="application/json", body=p.read_text() if p.is_file() else "null")
        self.ctx.route("**/stacks/*/stack.json", stack_json)
        pages = [p for p in ALL_PAGES if self.dod or p not in DOD_ONLY]
        self.qw = {"pages": pages, "actions": world["actions"], "pending": None}
        self.ctx.add_init_script(f"window.__NET = {json.dumps(world['net'])};")
        self.ctx.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                 "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
        self.page = self.ctx.new_page()
        self.problems: list[str] = []
        self.where = ""
        self.page.on("console", lambda m: m.type == "error" and self.problems.append(f"{self.where}: console: {m.text.splitlines()[0][:200]}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"{self.where}: pageerror: {str(e).splitlines()[0][:200]}"))
        self.base, self.out, self.report = base_url, out, report
        self.theme, self.viewport, self.n = theme, viewport, 0
        out.mkdir(parents=True, exist_ok=True)

    def open(self, hash_, consent=True, pending=None):
        self.where = hash_
        self.qw["pending"] = pending
        self.page.add_init_script(f"window.__QW = {json.dumps(self.qw)};")
        self.loads = getattr(self, "loads", 0) + 1          # a new query each time: a real load, not a hash change
        q = f"edition={self.edition}&theme={self.mode}&reset=1&load={self.loads}" + ("&consent=1" if consent and self.dod else "")
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{q}#{hash_}")
        try:
            self.page.wait_for_selector(".q-page, .q-consent", timeout=12000)
        except Exception:  # noqa: BLE001
            self.problems.append(f"{hash_}: no page drawn")
        self.page.wait_for_timeout(1400)

    def overflow(self, label):
        if self.viewport != "phone":
            return
        wide = self.page.evaluate("""() => { const w = document.documentElement.clientWidth; const out = [];
            for (const el of document.querySelectorAll('.q-main *')) { const r = el.getBoundingClientRect();
              if (r.width && r.right > w + 1 && getComputedStyle(el).position !== 'fixed') {
                const p = el.closest('[class*="scroll"], .q-table-wrap, .q-tabs, pre, .q-plog, [style*=overflow]');
                if (!p) out.push((el.className && el.className.baseVal === undefined ? el.className : el.tagName) + ' ' + Math.round(r.right - w) + 'px'); } }
            return out.slice(0, 6); }""")
        if wide:
            self.problems.append(f"{label}: wider than the phone: {', '.join(wide)}")

    def contrast(self, label):
        """Text whose color against its painted background is under WCAG AA (4.5:1, 3:1 for large text). Only
        solid backgrounds are judged (a gradient or image behind the text is skipped)."""
        if self.viewport != "desktop":
            return
        low = self.page.evaluate(CONTRAST_JS)
        for item in low[:8]:
            self.problems.append(f"{label}: contrast {item}")

    def shot(self, label, full=True):
        self.n += 1
        path = self.out / f"{self.n:02d}-{label}.png"
        self.overflow(label)
        self.contrast(label)
        if full:
            self.page.evaluate("window.scrollTo(0, 0)")
            h = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
            main = self.page.evaluate("(() => { const m = document.querySelector('.q-main'); return m ? m.scrollHeight + 80 : 0; })()")
            self.page.set_viewport_size({"width": self.size["width"], "height": min(max(self.size["height"], h, main), 9000)})
            self.page.wait_for_timeout(250)
        self.page.screenshot(path=str(path))
        if full:
            self.page.set_viewport_size(self.size)
            self.page.wait_for_timeout(120)
        return path

    def step(self, kind, arg):
        if kind == "click":
            loc = self.page.get_by_role("button", name=arg, exact=False)
            if not loc.count():
                loc = self.page.get_by_text(arg, exact=False)
            loc.first.click(timeout=4000)
        elif kind == "css":
            self.page.locator(arg).first.click(timeout=4000)
        elif kind == "hash":
            self.page.evaluate(f"window.location.hash = {json.dumps(arg)}")
        self.page.wait_for_timeout(900)

    def flush(self):
        if self.problems:
            self.report.write(f"[{self.theme} {self.viewport}]\n" + "".join(f"  {p}\n" for p in self.problems))
            self.report.flush()
        self.problems = []

    def close(self):
        self.flush()
        self.ctx.close()


def run_theme(browser, base_url, worlds, theme, viewport, out_root, report, pages_only):
    edition, _mode = THEMES[theme]
    dod = edition.startswith("dod")
    world = worlds[edition]
    r = Run(browser, base_url, world, theme, viewport, out_root / theme / viewport, report)
    try:
        if not pages_only and (Path(os.environ.get("QUORATE_COCKPIT_STATIC", "/opt/quorate-dev/ui-research")) / "login.html").is_file():
            # Cockpit's own login page with Quorate's branding (U1's preview: Cockpit's login.html and login.css)
            r.where = "login"
            r.page.goto(f"{base_url}/login/{edition}/login.html?banner={'1' if dod else '0'}&host={'q-field-01' if dod else 'quorate'}")
            r.page.wait_for_timeout(900)
            r.shot("login", full=True)
        if dod and not pages_only:
            r.open("/home", consent=False)
            r.shot("consent-gate", full=False)
        for page in ALL_PAGES:
            if page in DOD_ONLY and not dod:
                continue
            if pages_only and page not in pages_only:
                continue
            hash_ = "/wizard/all" if page == "wizard" else f"/{page}"
            r.open(hash_)
            r.shot(page)
            for name, steps in dialogs(page, dod):
                try:
                    r.open(hash_)
                    for kind, arg in steps:
                        r.step(kind, arg)
                    r.shot(f"{page}-{name}", full=name == "module")
                except Exception as exc:  # noqa: BLE001
                    r.problems.append(f"{page}-{name}: {str(exc).splitlines()[0][:160]}")
            r.flush()
        if not pages_only:
            r.open("/home", pending=PENDING)
            r.shot("keep-settings", full=False)
    finally:
        r.close()


def contact_sheet(out_root: Path, theme: str) -> Path | None:
    """One tall PNG: every page of the theme as a thumbnail (desktop first, then phone), labelled."""
    from PIL import Image, ImageDraw, ImageFont
    rows = []
    for vp, tw, th, cols in (("desktop", 420, 540, 4), ("phone", 180, 390, 8)):
        files = sorted((out_root / theme / vp).glob("*.png"))
        if files:
            rows.append((vp, files, tw, th, cols))
    if not rows:
        return None
    pad, label_h, head_h = 18, 26, 64
    width = max(cols * (tw + pad) + pad for _, _, tw, _, cols in rows)
    total = head_h
    for _, files, tw, th, cols in rows:
        total += 40 + ((len(files) + cols - 1) // cols) * (th + label_h + pad)
    dark = "light" not in theme
    bg, fg, mute = ((14, 17, 26), (236, 239, 247), (150, 158, 178)) if dark else ((243, 245, 250), (20, 24, 36), (92, 100, 120))
    sheet = Image.new("RGB", (width, total), bg)
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 15)
        big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 24)
    except OSError:
        font = big = ImageFont.load_default()
    draw.text((pad, 18), f"Quorate Control Center: {theme}  ({time.strftime('%Y-%m-%d')})", fill=fg, font=big)
    y = head_h
    for vp, files, tw, th, cols in rows:
        draw.text((pad, y + 8), f"{vp} ({'1440 x 900' if vp == 'desktop' else '390 x 844'}), {len(files)} screens", fill=mute, font=font)
        y += 40
        for i, f in enumerate(files):
            cx, cy = pad + (i % cols) * (tw + pad), y + (i // cols) * (th + label_h + pad)
            im = Image.open(f).convert("RGB")
            scale = tw / im.width
            im = im.resize((tw, max(1, int(im.height * scale))), Image.LANCZOS)
            im = im.crop((0, 0, tw, min(th, im.height)))
            sheet.paste(im, (cx, cy))
            draw.rectangle((cx - 1, cy - 1, cx + tw, cy + im.height), outline=mute)
            draw.text((cx, cy + th + 5), f.stem, fill=fg, font=font)
        y += ((len(files) + cols - 1) // cols) * (th + label_h + pad)
    path = out_root / f"contact-{theme}.png"
    sheet.save(path, optimize=True)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/final")
    ap.add_argument("--only", default="")
    ap.add_argument("--pages", default="")
    ap.add_argument("--viewports", default="desktop,phone")
    ap.add_argument("--no-sheets", action="store_true")
    ap.add_argument("--sheets-only", action="store_true")
    args = ap.parse_args(argv)
    out = Path(args.out)
    themes = [t for t in (args.only.split(",") if args.only else THEMES) if t]
    if not args.sheets_only:
        worlds = {ed: final_world.build(ed) for ed in final_world.EDITIONS}
        server, port = start(0)
        pages_only = [p for p in args.pages.split(",") if p]
        with (out / "report.txt").open("a" if pages_only else "w") as report, sync_playwright() as p:
            browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--force-color-profile=srgb"])
            for theme in themes:
                for vp in args.viewports.split(","):
                    run_theme(browser, f"http://127.0.0.1:{port}", worlds, theme, vp, out, report, pages_only)
            browser.close()
        server.shutdown()
    if not args.no_sheets:
        for theme in themes:
            path = contact_sheet(out, theme)
            if path:
                print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
