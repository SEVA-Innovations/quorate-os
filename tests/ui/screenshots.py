#!/usr/bin/python3
"""Screenshots of the Control Center (fake cockpit, Cockpit's CSP) and of the Cockpit login branding.

  python3 tests/ui/screenshots.py [--out DIR] [--only consumer-dark,dod-dark] [--quick]

Needs python3 with playwright and /usr/bin/google-chrome. Writes PNGs to /opt/quorate-dev/shots/quorate2/ui/ by
default (never into the repository) and fails if the page logged an error or broke the Content-Security-Policy.
The login preview needs Cockpit's login.html/login.css in $QUORATE_COCKPIT_STATIC (fetched once from GitHub).
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent / "harness"))
from serve import start  # noqa: E402

THEMES = {
    "consumer-dark": "edition=consumer-server&theme=auto",
    "consumer-light": "edition=consumer-server&theme=light",
    "dod-dark": "edition=dod-server&theme=auto&consent=1",
}
VIEWPORTS = {"desktop": (1440, 900, 1), "mobile": (390, 844, 2)}
COCKPIT_RAW = "https://raw.githubusercontent.com/cockpit-project/cockpit/main/pkg/static/"


class Run:
    def __init__(self, browser, base, out, name, viewport):
        w, h, dsf = VIEWPORTS[viewport]
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf,
                                       reduced_motion="reduce")
        self.page = self.ctx.new_page()
        self.base, self.out, self.prefix = base, out, f"{name}-{viewport}"
        self.n = 0
        self.problems: list[str] = []
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                  "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")

    def open(self, query, hash_):
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{query}&reset=1#{hash_}")
        self.page.wait_for_selector(".q-main, .q-consent", timeout=10000)
        self.page.wait_for_timeout(700)

    def shot(self, label, full=False):
        self.n += 1
        path = self.out / f"{self.prefix}-{self.n:02d}-{label}.png"
        self.page.wait_for_timeout(250)
        if not full:
            self.page.screenshot(path=str(path))
            return path
        # "full": grow the window to the page's height, so sticky bars sit where they would at the end of a scroll
        size = self.page.viewport_size
        self.page.evaluate("window.scrollTo(0, 0)")
        height = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
        self.page.set_viewport_size({"width": size["width"], "height": max(size["height"], height)})
        self.page.wait_for_timeout(300)
        height = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
        self.page.set_viewport_size({"width": size["width"], "height": max(size["height"], height)})
        self.page.wait_for_timeout(200)
        self.page.screenshot(path=str(path))
        self.page.set_viewport_size(size)
        return path

    def click(self, name, wait=450):
        self.page.get_by_role("button", name=name, exact=False).first.click()
        self.page.wait_for_timeout(wait)

    def close(self):
        self.ctx.close()


def wizard_flow(r: Run, query: str, quick: bool):
    r.open(f"{query}&first=1&apply=hold&delay=60", "/wizard")
    r.shot("wizard-intro", full=True)
    r.click("Get started")
    step = 0
    while True:
        title = r.page.locator(".q-step__title").inner_text().strip().lower()
        step += 1
        if not quick or step in (1, 2, 3):
            r.shot(f"step-{step}-{title}", full=True)
        btn = r.page.locator(".q-wizard__footer .q-btn--primary")
        label = btn.inner_text().strip()
        btn.click()
        r.page.wait_for_timeout(450)
        if r.page.locator(".q-field__error").count():
            r.shot(f"step-{step}-blocked", full=True)
            raise RuntimeError(f"step {step} ({title}) did not validate")
        if label == "Review":
            break
        if step > 12:
            raise RuntimeError("the wizard did not reach the review")
    r.shot("review", full=True)
    r.click("Set up this server", wait=300)
    for _ in range(150):  # wait_for_function would need 'unsafe-eval', which Cockpit's CSP (rightly) refuses
        if r.page.evaluate("window.__releaseApply !== undefined"):
            break
        r.page.wait_for_timeout(100)
    r.page.wait_for_timeout(500)
    r.shot("apply-log")
    r.page.evaluate("window.__releaseApply()")
    r.page.wait_for_selector(".q-result", timeout=15000)
    r.page.wait_for_timeout(600)
    r.shot("success", full=True)


def extras(r: Run, query: str, dod: bool):
    r.open(query, "/wizard")
    r.shot("setup-overview", full=True)
    r.open(f"{query}&first=1", "/wizard")
    r.click("Get started")
    r.page.locator("#f-system-hostname").fill("Not a valid name!")
    r.click("Continue")
    r.shot("validation")
    # Connect step: actions and QR
    r.page.locator("#f-system-hostname").fill("quorate")
    r.click("Continue")
    r.click("Continue")
    if not dod:
        r.click("Connect to Tailscale", wait=1200)
        r.page.locator('[data-module="remote-access"]').scroll_into_view_if_needed()
        r.shot("action-qr")
        r.click("Continue")
        r.click("Show it once", wait=500)
        r.page.locator('[data-module="vault"]').scroll_into_view_if_needed()
        r.shot("secret-reveal")
    else:
        r.page.locator('[data-module="remote-access"] [role="switch"]').click()
        r.page.locator('[data-module="remote-access"] .q-choice').nth(1).click()
        r.page.wait_for_timeout(300)
        r.page.locator('[data-module="remote-access"]').scroll_into_view_if_needed()
        r.shot("fips-warning")
    r.open(query.replace("consent=1", "consent=0") + "&admin=0", "/home")
    r.shot("admin-needed")


def mobile_extras(r: Run, query: str):
    r.open(query, "/home")
    r.page.locator(".q-topbar__menu").click()
    r.page.wait_for_timeout(500)
    r.shot("drawer")


def login_previews(browser, base, out):
    static = Path(os.environ.get("QUORATE_COCKPIT_STATIC", "/opt/quorate-dev/ui-research"))
    static.mkdir(parents=True, exist_ok=True)
    for name in ("login.css", "login.html"):
        if not (static / name).exists():
            urllib.request.urlretrieve(COCKPIT_RAW + name, static / name)
    shots = []
    for edition in ("consumer-server", "dod-server"):
        for name, (w, h, dsf) in VIEWPORTS.items():
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf)
            page = ctx.new_page()
            page.goto(f"{base}/login/{edition}/login.html?banner={'1' if edition.startswith('dod') else '0'}")
            page.wait_for_timeout(700)
            path = out / f"login-{edition}-{name}.png"
            page.screenshot(path=str(path))
            shots.append(path)
            ctx.close()
    return shots


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/ui")
    ap.add_argument("--only", default="")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--no-login", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    server, port = start(0)
    base = f"http://127.0.0.1:{port}"
    problems = []
    count = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        for name, query in THEMES.items():
            if args.only and name not in args.only.split(","):
                continue
            for viewport in VIEWPORTS:
                r = Run(browser, base, out, name, viewport)
                r.open(query, "/home")
                r.shot("home", full=viewport == "desktop")
                wizard_flow(r, query, args.quick)
                if viewport == "desktop":
                    extras(r, query, name.startswith("dod"))
                else:
                    mobile_extras(r, query)
                if name.startswith("dod") and viewport == "desktop":
                    r.open(query.replace("consent=1", "consent=0"), "/home")
                    r.shot("consent")
                problems += [f"{r.prefix}: {x}" for x in r.problems]
                count += r.n
                r.close()
        if not args.no_login:
            count += len(login_previews(browser, base, out))
        browser.close()
    server.shutdown()
    print(f"{count} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
