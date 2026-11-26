#!/usr/bin/python3
"""Screenshots of every first-run wizard screen (fake engine, Cockpit's CSP), for consumer-dark, consumer-light and
dod-dark at 1440x900 and 390x844.

  python3 tests/ui/firstrun_screenshots.py [--out DIR] [--only consumer-dark,dod-dark] [--viewport desktop|mobile]
                                           [--serve PORT]   (just serve, for trying it in a browser)

Needs python3 with playwright and /usr/bin/google-chrome. PNGs go to /opt/quorate-dev/shots/quorate2/wizard/ (never
into the repository). Fails if the page logged an error or broke the Content-Security-Policy. The fake is
tests/ui/harness/firstrun-cockpit.js with the fixtures in tests/ui/fixtures/firstrun/.
"""

from __future__ import annotations

import argparse
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE / "harness"))
from serve import Handler  # noqa: E402

FIXTURES = HERE / "fixtures/firstrun"
NOTICES = REPO / "src/desktop/dod/notices"
THEMES = {
    "consumer-dark": "edition=consumer-server&theme=auto",
    "consumer-light": "edition=consumer-server&theme=light",
    "dod-dark": "edition=dod-server&theme=auto&consent=1",
}
VIEWPORTS = {"desktop": (1440, 900, 1), "mobile": (390, 844, 2)}


class FirstRunHandler(Handler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path == "/cockpit/base1/cockpit.js":
            return self.send_file(HERE / "harness/firstrun-cockpit.js")
        if path.startswith("/fixtures/firstrun/"):
            return self.send_file(FIXTURES / Path(path).name)
        if path.startswith("/notices/"):
            return self.send_file(NOTICES / Path(path).name)
        return super().do_GET()


def start(port: int = 0):
    server = ThreadingHTTPServer(("127.0.0.1", port), FirstRunHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


class Run:
    def __init__(self, browser, base, out, name, viewport):
        w, h, dsf = VIEWPORTS[viewport]
        self.viewport = viewport
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf, reduced_motion="reduce")
        self.page = self.ctx.new_page()
        self.base, self.out, self.prefix = base, out, f"{name}-{viewport}"
        self.problems: list[str] = []
        self.shots: list[Path] = []
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                  "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")

    def open(self, query, hash_="/wizard"):
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{query}#{hash_}")
        self.page.wait_for_selector(".q-fr, .q-consent", timeout=15000)
        self.page.wait_for_timeout(500)

    def reload(self):
        """Close and open again, the way a person comes back (the URL without reset=1)."""
        url = self.page.url.replace("&reset=1", "")
        self.page.goto("about:blank")
        self.page.goto(url)
        self.page.wait_for_selector(".q-fr", timeout=15000)
        self.page.wait_for_timeout(500)

    def shot(self, label, full=True):
        path = self.out / f"{self.prefix}-{label}.png"
        self.page.wait_for_timeout(250)
        if not full:
            self.page.screenshot(path=str(path))
        else:
            size = self.page.viewport_size
            self.page.evaluate("window.scrollTo(0, 0)")
            for _ in range(2):
                height = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
                self.page.set_viewport_size({"width": size["width"], "height": max(size["height"], height)})
                self.page.wait_for_timeout(250)
            self.page.screenshot(path=str(path))
            self.page.set_viewport_size(size)
        self.shots.append(path)
        return path

    def click(self, name, wait=350):
        self.page.get_by_role("button", name=name, exact=False).first.click()
        self.page.wait_for_timeout(wait)

    def step(self):
        return self.page.locator(".q-step").first.get_attribute("data-step")

    def cont(self, wait=350):
        self.page.locator(".q-wizard__footer .q-btn--primary").click()
        self.page.wait_for_timeout(wait)
        if self.page.locator(".q-fr .q-field__error, .q-fr .q-notice.q-tone--danger").count():
            self.shot(f"blocked-{self.step()}")
            raise RuntimeError(f"step {self.step()} did not validate")

    def until_step(self, step_id, limit=16):
        for _ in range(limit):
            if self.step() == step_id:
                return
            self.cont()
        raise RuntimeError(f"never reached step {step_id}")

    def wait(self, js, timeout=20000):
        for _ in range(timeout // 100):  # wait_for_function would need 'unsafe-eval', which Cockpit's CSP refuses
            if self.page.evaluate(js):
                return
            self.page.wait_for_timeout(100)
        raise RuntimeError(f"timed out: {js}")

    def close(self):
        self.ctx.close()


def fill(r, sel, text):
    r.page.locator(sel).fill(text)
    r.page.wait_for_timeout(120)


def start_wizard(r, dod):
    r.click("Begin setup" if dod else "Let’s go")
    r.page.locator(f'[data-preset="{"cipher" if dod else "family"}"]').click()
    r.page.wait_for_timeout(250)


def add_people(r, dod):
    people = [("A. Chen", "analyst"), ("R. Patel", "operator")] if dod else [("Aroha Ngata", "Family"), ("Tama", "Guest")]
    for name, role in people:
        fill(r, "#q-fr-p-name", name)
        r.page.locator(".q-fr-role", has_text=role.capitalize() if dod else role).first.click()
        r.page.locator(".q-fr-composer__foot .q-btn").first.click()
        r.page.wait_for_timeout(250)
    if not dod:
        fill(r, "#q-fr-l-name", "Living room TV")
        for app in ("Plex", "Jellyfin"):
            loc = r.page.locator('[data-module="logins"] .q-chip', has_text=app)
            if loc.count():
                loc.first.click()
        r.page.locator('[data-module="logins"] .q-fr-composer__foot .q-btn').click()
        r.page.wait_for_timeout(250)
    else:
        fill(r, "#q-fr-l-name", "Capture bay 1")
        r.page.locator('[data-module="logins"] .q-fr-seg__opt', has_text="Capture").click()
        r.page.locator('[data-module="logins"] .q-fr-composer__foot .q-btn').click()
        r.page.wait_for_timeout(250)


def add_devices(r, dod):
    if not dod:
        r.page.locator('[data-module="remote-access"] .q-fr-composer__foot .q-btn').click()
        r.page.wait_for_timeout(200)
        r.page.locator("#q-fr-d-owner").select_option(index=1)
        r.page.locator('[data-module="remote-access"] .q-fr-seg__opt', has_text="Laptop").click()
        r.page.locator('[data-module="remote-access"] .q-fr-composer__foot .q-btn').click()
        r.page.wait_for_timeout(200)
    fill(r, "#q-fr-c-name", "Router" if not dod else "Core switch")
    if dod:
        r.page.locator('[data-module="vault"] .q-fr-seg__opt', has_text="Switch").click()
    fill(r, "#q-fr-c-addr", "192.168.1.1" if not dod else "10.20.0.2")
    r.page.locator('[data-module="vault"] .q-fr-composer__foot .q-btn').click()
    r.page.wait_for_timeout(250)


def main_flow(r, query, dod):
    r.open(f"{query}&reset=1&hold=ai&delay=45")
    r.shot("01-welcome")
    start_wizard(r, dod)
    r.shot("02-purpose")
    n = 3
    order = ["machine", "dod", "storage", "connect", "people", "devices", "apps", "ai", "security", "advanced"]
    for sid in order:
        if sid == "dod" and not dod or sid == "security" and dod:
            continue
        r.until_step(sid)
        if sid == "people":
            add_people(r, dod)
        if sid == "devices":
            add_devices(r, dod)
        if sid == "ai" and not dod:
            fill(r, ".q-fr-hf .q-input", "Qwen/Qwen3-Coder-30B-A3B-Instruct")
            r.page.locator(".q-fr-hf .q-btn").click()
            r.click("Look for packs", wait=250)
        if sid == "ai" and dod:
            r.click("Look for packs", wait=250)
        r.shot(f"{n:02d}-{sid}")
        n += 1
    r.cont()
    r.shot(f"{n:02d}-review")
    n += 1
    r.page.locator(".q-wizard__footer .q-btn--primary").click()
    r.wait("window.__releaseApply !== undefined")
    r.page.wait_for_timeout(600)
    r.shot(f"{n:02d}-apply", full=False)
    n += 1
    r.page.evaluate("window.__releaseApply()")
    r.page.wait_for_selector(".q-fr-finish", timeout=30000)
    r.wait("!document.querySelector('.q-fr-hand__wait')")
    if dod:
        r.page.locator(".q-fr-hand .q-secret .q-btn").first.click()
    r.page.wait_for_timeout(600)
    r.shot(f"{n:02d}-finish")


def failure_flow(r, query, dod):
    r.open(f"{query}&reset=1&fail=ai&delay=25")
    start_wizard(r, dod)
    r.until_step("people")
    add_people(r, dod)
    r.until_step("ai")
    for _ in range(10):
        r.cont()
        if r.page.locator('.q-step[data-step="review"]').count():
            break
    r.page.locator(".q-wizard__footer .q-btn--primary").click()
    r.page.wait_for_selector(".q-fr-apply__actions", timeout=30000)
    r.page.wait_for_timeout(400)
    r.shot("20-apply-failed")
    r.page.locator('[data-row="ai"] .q-btn', has_text="Retry").click()
    r.page.wait_for_selector(".q-fr-finish", timeout=30000)
    r.wait("!document.querySelector('.q-fr-hand__wait')")
    r.page.wait_for_timeout(500)
    r.shot("21-finish-after-retry")


def resume_flow(r, query, dod):
    r.open(f"{query}&reset=1")
    start_wizard(r, dod)
    r.until_step("people")
    add_people(r, dod)
    r.reload()
    r.shot("22-resume")
    r.click("Continue", wait=500)
    r.shot("23-resumed-people")
    # interrupted: the browser closes while setup runs
    r.open(f"{query}&reset=1&stop=identity&delay=25")
    start_wizard(r, dod)
    for _ in range(14):
        r.cont()
        if r.page.locator('.q-step[data-step="review"]').count():
            break
    r.page.locator(".q-wizard__footer .q-btn--primary").click()
    r.wait("!!document.querySelector('[data-row=\"identity\"].is-active')")
    r.page.goto(f"{r.base}/cockpit/quorate/index.html?{query}#/wizard")
    r.page.wait_for_selector(".q-fr-interrupted", timeout=15000)
    r.page.wait_for_timeout(400)
    r.shot("24-interrupted")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/wizard")
    ap.add_argument("--only", default="")
    ap.add_argument("--viewport", default="")
    ap.add_argument("--flows", default="main,failure,resume")
    ap.add_argument("--serve", type=int, default=None)
    args = ap.parse_args()
    if args.serve is not None:
        srv, port = start(args.serve)
        print(f"http://127.0.0.1:{port}/cockpit/quorate/index.html?edition=consumer-server&reset=1#/wizard")
        threading.Event().wait()
        return 0
    from playwright.sync_api import sync_playwright

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    server, port = start(0)
    base = f"http://127.0.0.1:{port}"
    problems, count = [], 0
    flows = {"main": main_flow, "failure": failure_flow, "resume": resume_flow}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        for name, query in THEMES.items():
            if args.only and name not in args.only.split(","):
                continue
            for viewport in VIEWPORTS:
                if args.viewport and viewport != args.viewport:
                    continue
                for fname in args.flows.split(","):
                    r = Run(browser, base, out, name, viewport)
                    try:
                        flows[fname](r, query, name.startswith("dod"))
                    except Exception as exc:  # keep going; report at the end
                        problems.append(f"{r.prefix} {fname}: {exc}")
                        try:
                            r.shot(f"zz-error-{fname}", full=False)
                        except Exception:  # noqa: BLE001
                            pass
                    problems += [f"{r.prefix} {fname}: {x}" for x in r.problems]
                    count += len(r.shots)
                    r.close()
        browser.close()
    server.shutdown()
    print(f"{count} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
