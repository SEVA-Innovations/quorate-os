#!/usr/bin/python3
"""Screenshots of S1's pages (Network, Devices) in the Control Center with the fake cockpit and Cockpit's CSP.

  python3 tests/ui/network_screenshots.py [--out DIR] [--only consumer-dark,dod-dark]

Uses tests/ui/harness/serve.py (U1) and adds tests/ui/network-fake.js plus the samples in
tests/ui/network-samples.json (python3 tests/ui/network_samples.py makes them from the real modules). Writes PNGs to
/opt/quorate-dev/shots/quorate2/network/ (never into the repository); fails on a console error or a CSP violation.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "harness"))
from serve import start  # noqa: E402

THEMES = {"consumer-dark": ("consumer", "edition=consumer-server&theme=auto"),
          "consumer-light": ("consumer", "edition=consumer-server&theme=light"),
          "dod-dark": ("dod", "edition=dod-server&theme=auto&consent=1")}
VIEWPORTS = {"desktop": (1440, 900, 1), "mobile": (390, 844, 2)}
PAGES = "home,wizard,network,devices"


def actions(family: dict, pending: bool) -> dict:
    devices = family["devices"]
    return {
        "remote-access/list_devices": {"ok": True, "values": {"devices": devices, "methods": family["methods"]}},
        "remote-access/enroll_device": family["enroll"],
        "remote-access/remove_device": {"ok": True, "message": "Removed."},
        "identity/list_people": {"ok": True, "values": {"people": family["people"]}},
        "network/confirm": {"ok": True, "message": "Kept. The new settings stay."},
        "network/revert": {"ok": True, "message": "Undone."},
        "firewall/confirm": {"ok": True, "message": "Kept."},
        "network/import_vpn": {"ok": True, "message": "Imported the VPN."},
    }


class Shots:
    def __init__(self, browser, base, out, name, viewport, family, pending):
        w, h, dsf = VIEWPORTS[viewport]
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf,
                                       reduced_motion="reduce")
        fake = (HERE / "harness/fake-cockpit.js").read_text() + "\n" + (HERE / "network-fake.js").read_text()
        self.ctx.route("**/cockpit/base1/cockpit.js",
                       lambda route: route.fulfill(status=200, content_type="text/javascript", body=fake))
        status = json.loads(json.dumps(family["status"]))
        if pending and not status["network"].get("pending"):
            p = {"module": "network", "reason": "Network: a new address", "seconds_left": 152, "deadline": 0,
                 "action": "confirm", "reach": ["https://192.168.1.20:9090/cockpit/@localhost/quorate/index.html#/network"]}
            status["network"]["pending"] = p
            status["network"]["pendings"] = [p]
        if not pending:
            status["network"]["pending"] = None
            status["network"]["pendings"] = []
            status["firewall"]["pending"] = None
        net = {"status": status, "actions": actions(family, pending)}
        self.ctx.add_init_script(f"window.__NET = {json.dumps(net)};")
        self.ctx.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                 "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
        self.page = self.ctx.new_page()
        self.problems: list[str] = []
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.base, self.out, self.prefix, self.n = base, out, f"{name}-{viewport}", 0

    def open(self, query, hash_):
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{query}&reset=1&pages={PAGES}#{hash_}")
        self.page.wait_for_selector(".q-net", timeout=10000)
        self.page.wait_for_timeout(900)

    def shot(self, label, full=False):
        """full: the window grows to the page's height (as tests/ui/screenshots.py), so fixed parts stay right."""
        self.n += 1
        path = self.out / f"{self.prefix}-{self.n:02d}-{label}.png"
        self.page.wait_for_timeout(300)
        if not full:
            self.page.screenshot(path=str(path))
            return path
        size = self.page.viewport_size
        self.page.evaluate("window.scrollTo(0, 0)")
        for _ in range(2):
            height = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
            self.page.set_viewport_size({"width": size["width"], "height": max(size["height"], height)})
            self.page.wait_for_timeout(250)
        self.page.screenshot(path=str(path))
        self.page.set_viewport_size(size)
        return path

    def click(self, text, wait=500):
        self.page.get_by_role("button", name=text, exact=False).first.click()
        self.page.wait_for_timeout(wait)

    def close(self):
        self.ctx.close()


def run(browser, base, out, name, viewport):
    fam_key, query = THEMES[name]
    family = json.loads((HERE / "network-samples.json").read_text())[fam_key]
    dod = fam_key == "dod"
    shots = []
    s = Shots(browser, base, out, name, viewport, family, pending=False)
    s.open(query, "/network")
    shots.append(s.shot("network", full=True))
    s.page.get_by_role("tab", name="Firewall").click()
    shots.append(s.shot("network-firewall", full=True))
    if dod:
        s.page.get_by_role("tab", name="NIST SP 800-171").click()
        shots.append(s.shot("network-controls", full=True))
    elif viewport == "desktop":
        s.page.locator(".q-net-side .q-card", has_text="VPN service").get_by_role("button").first.click()
        s.page.wait_for_timeout(500)
        s.page.locator("#net-wg").fill("[Interface]\nPrivateKey = (from your VPN service)\nAddress = 10.5.0.2/32\n\n"
                                       "[Peer]\nPublicKey = (theirs)\nEndpoint = nz87.vpn.example.net:51820\n")
        shots.append(s.shot("network-vpn-import"))
        s.page.keyboard.press("Escape")
    s.open(query, "/devices")
    s.page.wait_for_selector(".q-net-person, .q-empty", timeout=10000)
    shots.append(s.shot("devices", full=True))
    s.click("Add a device")
    if not dod:
        s.page.locator("#dev-name").fill("Mia's laptop")
    else:
        s.page.locator("#dev-name").fill("Field tablet")
    shots.append(s.shot("devices-add"))
    s.click("Make the code", wait=900)
    shots.append(s.shot("devices-add-result"))
    if dod:
        s.click("Show it once", wait=400)
        shots.append(s.shot("devices-add-secret"))
    s.click("Done")
    s.click("Trust this server")
    shots.append(s.shot("devices-trust"))
    s.page.keyboard.press("Escape")
    if viewport == "desktop":
        s.page.locator(".q-net-device .q-btn--icon-only").first.click()
        s.page.wait_for_timeout(400)
        shots.append(s.shot("devices-remove"))
        s.page.keyboard.press("Escape")
    problems = list(s.problems)
    s.close()
    p = Shots(browser, base, out, name, viewport, family, pending=True)
    p.n = len(shots)
    p.open(query, "/network")
    shots.append(p.shot("network-pending"))
    problems += p.problems
    p.close()
    return shots, problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/network")
    ap.add_argument("--only", default="consumer-dark,dod-dark")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    server, port = start(0)
    base = f"http://127.0.0.1:{port}"
    problems, count = [], 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path="/usr/bin/google-chrome")
        for name in THEMES:
            if args.only and name not in args.only.split(","):
                continue
            for viewport in VIEWPORTS:
                shots, probs = run(browser, base, out, name, viewport)
                count += len(shots)
                problems += [f"{name}-{viewport}: {x}" for x in probs]
        browser.close()
    server.shutdown()
    print(f"{count} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
