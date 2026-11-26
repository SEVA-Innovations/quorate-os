#!/usr/bin/python3
"""Screenshots of the Apps page (S5) with U1's harness (fake cockpit, Cockpit's CSP), its data from the real modules
(tests/ui/fixtures/apps-<edition>.json, see apps_fixture.py) and answers for the cipher actions:

  python3 tests/ui/apps_shots.py [--out DIR]        default /opt/quorate-dev/shots/quorate2/apps/

Fails when the page logs an error or breaks the Content-Security-Policy. U1's files are not changed: the fake cockpit
and the status fixture are extended on the way to the browser (Playwright routes)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "harness"))
from serve import start  # noqa: E402

THEMES = {"consumer-dark": ("consumer-server", "theme=auto"), "dod-dark": ("dod-server", "theme=auto&consent=1")}
VIEWPORTS = {"desktop": (1440, 900, 1), "phone": (390, 844, 2)}
CODE = "Wx7k-Pq2M-Hn4R-Zt8B"            # made up for the picture
ACTIONS = {
    "show_sign_in": {"secret": CODE, "secret_label": "CIPHER setup code", "url": "https://cipher.quorate.internal",
                     "message": "Open CIPHER: its first visit asks for the administrator's name and password."},
    "update": {"message": "Updating CIPHER 0.20.1 to 0.21.0.", "values": {"update": {"running": True}}},
    "update_status": {"values": {"update": {"running": True, "state": "running", "next": 9, "lines": [
        "10:02:11 » Updating CIPHER 0.20.1 to 0.21.0", "10:02:12 · CIPHER version 0.21.0",
        "10:02:12 · ==> Checking the new version (every file)", "10:02:14 · ==> Building the new version while 0.20.1 keeps running",
        "10:31:40 · ==> Waiting until CIPHER is idle (--when-idle)", "10:31:40 ·   10:31 still busy: recording: Room 1",
        "10:52:10 · ==> Saving the database, .env and the files it replaces", "10:52:31 · ==> Starting CIPHER 0.21.0",
        "10:53:02 · Waiting until CIPHER answers"]}}},
    "add_capture_account": {"message": "CIPHER account capture-room-2 is made for Room 2 with the role operator (CIPHER's "
                                       "least role that may start and stop recordings).",
                            "secret": "Kp4s-Vq7N-Tc2M-Rb9X", "secret_label": "Password for capture-room-2",
                            "values": {"account": {"username": "capture-room-2"}}},
}


def routes(page, edition):
    fake = (HERE / "harness/fake-cockpit.js").read_text().replace(
        "const results = {", "const results = { ...(window.__extraActions || {}),", 1)
    page.route("**/cockpit/base1/cockpit.js", lambda r: r.fulfill(status=200, body=fake,
                                                                 headers={"Content-Type": "text/javascript"}))
    base = json.loads((HERE / f"fixtures/status-{edition}.json").read_text())
    extra = json.loads((HERE / f"fixtures/apps-{edition}.json").read_text())
    base["modules"].pop("apps", None)
    base["modules"].update(extra["modules"])
    base["state"] = {**(base.get("state") or {}), **extra["state"]}
    page.route(f"**/fixtures/status-{edition}.json",
               lambda r: r.fulfill(status=200, body=json.dumps(base), headers={"Content-Type": "application/json"}))
    page.add_init_script(f"window.__extraActions = {json.dumps(ACTIONS)};")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/apps")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    server, port = start(0)
    shots, problems = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        for name, (edition, query) in THEMES.items():
            for vp, (w, h, dsf) in VIEWPORTS.items():
                ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf,
                                          reduced_motion="reduce")
                page = ctx.new_page()
                page.on("console", lambda m: m.type in ("error", "warning") and problems.append(f"{name}-{vp}: {m.text}"))
                page.on("pageerror", lambda e: problems.append(f"{name}-{vp}: pageerror {e}"))
                page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                     "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
                routes(page, edition)
                page.goto(f"http://127.0.0.1:{port}/cockpit/quorate/index.html?edition={edition}&{query}"
                          f"&pages=home,wizard,apps&reset=1#/apps")
                page.wait_for_selector(".qa-page", timeout=15000)
                page.wait_for_timeout(900)

                def shot(label, full=False):
                    path = out / f"{name}-{vp}-{len(shots) + 1:02d}-{label}.png"
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(path), full_page=full)
                    shots.append(path)
                shot("apps", full=True)
                if edition.startswith("dod"):
                    page.get_by_role("button", name="Show the setup code").first.click()
                    page.wait_for_timeout(700)
                    page.locator(".qa-cipher .q-secret").scroll_into_view_if_needed()
                    shot("setup-code")
                    page.get_by_role("button", name="I saved it").first.click()
                    if vp == "desktop":
                        page.get_by_role("button", name="Update to 0.21.0").first.click()
                        page.wait_for_timeout(500)
                        shot("update-ask")
                        page.locator(".q-modal").get_by_role("button", name="Update to 0.21.0").click()
                        page.wait_for_timeout(1500)
                        shot("update-running")
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(300)
                    page.locator(".qa-capture").get_by_role("button", name="Add").click()
                    page.wait_for_timeout(300)
                    page.locator("#qa-cap").fill("Room 2")
                    page.get_by_role("button", name="Make the login").click()
                    page.wait_for_timeout(900)
                    page.locator(".q-modal").get_by_role("button", name="Show it once").click()
                    page.wait_for_timeout(500)
                    shot("capture-login")
                else:
                    page.locator('[data-stack="arr"] [role="switch"]').click()
                    page.wait_for_timeout(500)
                    shot("confirm")
                    page.get_by_role("button", name="Set it up").click()
                    page.wait_for_timeout(1800)
                    shot("installing")
                ctx.close()
        browser.close()
    server.shutdown()
    print(f"{len(shots)} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
