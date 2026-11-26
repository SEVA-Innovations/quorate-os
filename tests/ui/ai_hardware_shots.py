#!/usr/bin/python3
"""Screenshots of the AI hardware page (S7): consumer-dark and dod-dark, desktop and phone, with the install in
progress and "Add an AI device". Fake cockpit (tests/ui/harness/fake-cockpit.js + ai-hardware-cockpit.js), Cockpit's
CSP; fails on console errors or CSP violations.

  python3 tests/ui/ai_hardware_shots.py [--out /opt/quorate-dev/shots/quorate2/ai-drivers]
"""
from __future__ import annotations

import argparse
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "harness"))
from playwright.sync_api import sync_playwright  # noqa: E402
from screenshots import Run  # noqa: E402
from serve import Handler  # noqa: E402

THEMES = {"consumer-dark": "edition=consumer-server&theme=auto", "dod-dark": "edition=dod-server&theme=auto&consent=1"}


class AiHandler(Handler):
    def do_GET(self):  # noqa: N802
        if self.path.split("?", 1)[0] == "/cockpit/base1/cockpit.js":
            data = (HERE / "harness/fake-cockpit.js").read_bytes() + b"\n" + \
                (HERE / "harness/ai-hardware-cockpit.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return None
        return super().do_GET()


def wait(r: Run, selector: str, ms: int = 10000) -> None:
    r.page.wait_for_selector(selector, timeout=ms)
    r.page.wait_for_timeout(350)


def flow(r: Run, query: str, mobile: bool) -> None:
    r.open(query, "/ai-hardware")
    wait(r, ".q-aihw-comp")
    r.shot("page", full=True)
    if not mobile:
        r.page.locator(".q-aihw-comp", has_text="ROCm compute").locator(".q-aihw-more").click()
        r.page.wait_for_timeout(300)
        r.page.locator(".q-aihw-comps").scroll_into_view_if_needed()
        r.shot("details")
    # the install, held half-way
    r.open(query + "&install=hold", "/ai-hardware")
    wait(r, ".q-aihw-install")
    r.page.locator(".q-aihw-install .q-seg button", has_text="Driver pack").click()
    r.page.locator(".q-aihw-install .q-btn--primary").click()
    for _ in range(100):
        if r.page.evaluate("window.__releaseInstall !== undefined"):
            break
        r.page.wait_for_timeout(100)
    r.page.wait_for_timeout(400)
    r.shot("install-running")
    r.page.evaluate("window.__releaseInstall()")
    r.page.wait_for_selector(".q-plog.is-done", timeout=10000)
    r.page.wait_for_timeout(400)
    r.shot("install-done")
    r.page.locator(".q-modal__foot .q-btn--primary").click()
    r.page.wait_for_timeout(300)
    # add an AI device
    r.page.locator(".q-aihw-devices .q-section__head .q-btn--primary").click()
    wait(r, "#q-aihw-name")
    r.page.locator("#q-aihw-name").fill("DGX Spark")
    r.shot("add-device")
    r.page.locator(".q-modal__foot .q-btn--primary").click()
    wait(r, ".q-aihw-bigcode")
    r.shot("add-device-join", full=mobile)
    r.page.locator(".q-modal__foot .q-btn--primary").click()
    r.page.wait_for_timeout(300)
    if not mobile:
        r.page.locator(".q-aihw-worker").first.locator("button", has_text="Check").click()
        r.page.wait_for_timeout(800)
        r.page.locator(".q-aihw-devices").scroll_into_view_if_needed()
        r.shot("devices")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/ai-drivers")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), AiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        for name, query in THEMES.items():
            if args.only and name not in args.only.split(","):
                continue
            for viewport in ("desktop", "mobile"):
                r = Run(browser, base, out, f"ai-hardware-{name}", viewport)
                try:
                    flow(r, query, viewport == "mobile")
                finally:
                    problems += [f"{name}/{viewport}: {x}" for x in r.problems]
                    r.close()
        browser.close()
    server.shutdown()
    shots = sorted(out.glob("ai-hardware-*.png"))
    print(f"{len(shots)} screenshots in {out}")
    if problems:
        print("\n".join(problems))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
