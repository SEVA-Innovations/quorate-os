#!/usr/bin/python3
"""Screenshots of the People, Device vault and Logins pages (S2), with Cockpit's CSP and the fake cockpit plus
tests/ui/identity-fake.js for the identity actions.

  python3 tests/ui/screenshots_identity.py [--out DIR] [--only consumer-dark,dod-dark]

Writes PNGs to /opt/quorate-dev/shots/quorate2/identity/ by default (never into the repository); fails on console
errors or CSP violations.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "harness"))
from serve import start  # noqa: E402

THEMES = {
    "consumer-dark": "edition=consumer-server&theme=auto",
    "consumer-light": "edition=consumer-server&theme=light",
    "dod-dark": "edition=dod-server&theme=auto&consent=1",
    "desktop-dark": "edition=consumer-desktop&theme=auto",
}
VIEWPORTS = {"desktop": (1440, 900, 1), "mobile": (390, 844, 2)}
PAGES = "home,people,vault,logins,wizard"


class Run:
    def __init__(self, browser, base, out, name, viewport):
        w, hgt, dsf = VIEWPORTS[viewport]
        self.ctx = browser.new_context(viewport={"width": w, "height": hgt}, device_scale_factor=dsf,
                                       reduced_motion="reduce")
        fake = (HERE / "harness/fake-cockpit.js").read_text() + "\n" + (HERE / "identity-fake.js").read_text()
        self.ctx.route("**/cockpit/base1/cockpit.js",
                       lambda route: route.fulfill(status=200, content_type="text/javascript", body=fake))
        self.page = self.ctx.new_page()
        self.base, self.out, self.prefix = base, out, f"{name}-{viewport}"
        self.problems: list[str] = []
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                  "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
        self.mobile = viewport == "mobile"

    def open(self, query, hash_):
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{query}&pages={PAGES}&reset=1#{hash_}")
        self.page.wait_for_selector(".q-main", timeout=10000)
        self.page.wait_for_selector(".q-table, .q-empty, .q-notice", timeout=10000)
        self.page.wait_for_timeout(700)

    def shot(self, label, full=False):
        path = self.out / f"{self.prefix}-{label}.png"
        self.page.wait_for_timeout(300)
        if full:
            size = self.page.viewport_size
            height = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
            self.page.set_viewport_size({"width": size["width"], "height": max(size["height"], height)})
            self.page.wait_for_timeout(300)
            self.page.screenshot(path=str(path))
            self.page.set_viewport_size(size)
        else:
            self.page.screenshot(path=str(path))
        return path

    def sheet_go(self):
        self.page.locator(".q-sheet .q-sheet__foot .q-btn--primary").click()
        self.page.wait_for_timeout(600)

    def close(self):
        self.ctx.close()


def flow(r: Run, query: str, dod: bool, desktop: bool):
    # People
    r.open(query, "/people")
    r.shot("people", full=not r.mobile)
    r.page.get_by_role("button", name="Add a person").first.click()
    r.page.wait_for_selector("#person-name")
    r.page.locator("#person-name").fill("S. Nguyen" if dod else "Hemi Parata")
    r.page.locator("[data-key='groups'] label").nth(1).click()
    r.page.wait_for_timeout(200)
    r.shot("people-add")
    r.sheet_go()
    r.page.get_by_role("button", name="Show it once").click()
    r.page.wait_for_timeout(400)
    r.shot("people-added-once")
    r.page.get_by_role("button", name="I saved it").click()
    r.page.get_by_role("button", name="Done").click()
    r.page.wait_for_timeout(300)
    # Device vault
    r.open(query, "/vault")
    r.shot("vault", full=not r.mobile)
    r.page.get_by_role("button", name="Add a device").first.click()
    r.page.wait_for_selector("#device-name")
    r.page.locator("[data-key='kind'] label", has_text="Camera").click()
    r.page.locator("#device-name").fill("Garage camera")
    r.page.locator("#device-address").fill("https://10.20.5.12" if dod else "192.168.1.51")
    r.page.locator("[data-key='onvif'] [role='switch']").click()
    r.page.wait_for_timeout(200)
    r.page.locator("#device-current_password").fill("12345")
    r.shot("vault-add-camera", full=False)
    r.sheet_go()
    r.page.get_by_role("button", name="Show it once").click()
    r.page.wait_for_timeout(400)
    r.shot("vault-added-once")
    r.page.get_by_role("button", name="I saved it").click()
    r.page.get_by_role("button", name="Done").click()
    if dod:
        r.page.locator("[aria-label^='Show the']").first.click()
        r.page.wait_for_timeout(300)
        r.page.get_by_role("button", name="Show it (logged)").click()
        r.page.wait_for_timeout(500)
        r.shot("vault-reveal-logged")
        r.page.keyboard.press("Escape")
    # Logins
    r.open(query, "/logins")
    r.shot("logins", full=not r.mobile)
    first = "kiosk" if desktop else ("capture" if dod else "tv")
    cards = r.page.locator(".qi-kindcard:not([disabled])")
    (cards.filter(has_text="Kiosk") if desktop else cards).first.click()
    r.page.wait_for_selector(f"#login-{first}-name")
    r.page.locator(f"#login-{first}-name").fill("Ops wall" if desktop and dod else ("Field kit 2" if dod else
                                                                                   ("Hall screen" if desktop else "Bedroom TV")))
    r.shot("logins-add")
    r.sheet_go()
    r.shot("logins-added")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/identity")
    ap.add_argument("--only", default="")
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
                if name in ("consumer-light", "desktop-dark") and viewport == "mobile":
                    continue
                r = Run(browser, base, out, name, viewport)
                try:
                    flow(r, query, name.startswith("dod"), name.startswith("desktop"))
                except Exception as exc:  # noqa: BLE001 - keep the shot of where it stopped
                    r.shot("stopped-here")
                    problems.append(f"{r.prefix}: {exc}")
                problems += [f"{r.prefix}: {x}" for x in r.problems]
                count += len(list(out.glob(f"{r.prefix}-*.png")))
                r.close()
        browser.close()
    server.shutdown()
    print(f"{count} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
