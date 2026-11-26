#!/usr/bin/python3
"""Screenshots of the Directory page (S8), through U1's harness (fake cockpit, Cockpit's CSP), with the fixtures the
real module made (tests/ui/directory_fixtures.py) and the page's actions answered from them.

  python3 tests/ui/directory_shots.py [--out DIR] [--only dod-dark,...]

Writes PNGs to /opt/quorate-dev/shots/quorate2/directory/ (never into the repository); fails on console errors or
CSP violations.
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

FIX = HERE / "directory"
BASE = HERE / "fixtures"
# name: (edition, theme, [(state, status fixture, people fixture, interaction)])
SETS = {
    "dod-dark": ("dod-server", "dark", [("join", "status-dod-off", None, "discover"),
                                        ("host-choice", "status-dod-off", None, "host"),
                                        ("joined", "status-dod-joined", "people-dod-joined", None),
                                        ("hosting", "status-dod-hosting", "people-dod-hosting", None)]),
    "consumer-dark": ("consumer-server", "dark", [("join", "status-consumer-off", None, None),
                                                  ("joined", "status-dod-joined", "people-dod-joined", None)]),
}
VIEWPORTS = {"desktop": (1440, 900, 1), "phone": (390, 844, 2)}
PAGES = "home,wizard,directory"

INIT = """
(() => {
  const A = %s;
  const TOOL = "/usr/libexec/quorate/quorate-setup";
  function proc(value) {
    const p = new Promise((resolve) => setTimeout(() => resolve(JSON.stringify(value)), 120));
    p.stream = () => p; p.input = () => p; p.close = () => {};
    return p;
  }
  let real;
  Object.defineProperty(window, "cockpit", {
    configurable: true,
    get() { return real; },
    set(v) {
      const spawn = v.spawn.bind(v);
      v.spawn = (args, opts) => {
        if (args[0] === TOOL && args[1] === "action" && args[2] === "directory" && A[args[3]]) {
          return proc(A[args[3]]);
        }
        return spawn(args, opts);
      };
      real = v;
    },
  });
})();
"""


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text())


def status_for(edition: str, directory: dict) -> dict:
    s = json.loads((BASE / f"status-{edition}.json").read_text())
    s.setdefault("modules", {})["directory"] = directory
    return s


def actions(edition: str, people: str | None) -> dict:
    dod = edition.startswith("dod")
    out = {"discover": load("discover-ipa"), "preview": load("preview-join" if dod else "preview-consumer"),
           "admin_password": {"ok": True, "secret": "fixture-not-a-password"}}
    out["people_summary"] = load(people) if people else {"ok": True, "values": {"people": [], "writable": False}}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/directory")
    ap.add_argument("--only", default="")
    args = ap.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    only = [s for s in args.only.split(",") if s]
    server, port = start(0)
    base = f"http://127.0.0.1:{port}"
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        for name, (edition, theme, states) in SETS.items():
            if only and name not in only:
                continue
            for state, status_name, people, interaction in states:
                status = status_for(edition, load(status_name))
                acts = actions(edition, people)
                if interaction == "host":
                    acts["preview"] = load("preview-host")
                for vp, (w, h, dsf) in VIEWPORTS.items():
                    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf,
                                              reduced_motion="reduce")
                    page = ctx.new_page()
                    logged = []
                    page.on("console", lambda m, logged=logged: m.type == "error" and logged.append(m.text))
                    page.on("pageerror", lambda e, logged=logged: logged.append(f"pageerror: {e}"))
                    page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                         "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
                    page.add_init_script(INIT % json.dumps(acts))
                    body = json.dumps(status)
                    page.route(f"**/fixtures/status-{edition}.json",
                               lambda route, request, body=body: route.fulfill(status=200, content_type="application/json",
                                                                               body=body))
                    url = (f"{base}/cockpit/quorate/index.html?edition={edition}&theme={theme}&consent=1&reset=1"
                           f"&pages={PAGES}&view=directory#/directory")
                    page.goto(url)
                    try:
                        page.wait_for_selector(".q-dir", timeout=30000)
                    except Exception:
                        print("did not render:", url, logged, page.inner_text("body")[:400])
                        raise
                    page.wait_for_timeout(900)
                    if interaction == "discover":
                        page.fill("#dir-domain", "corp.example.test")
                        page.click("button:has-text('Find the domain')")
                        page.wait_for_selector(".q-dir__found", timeout=5000)
                        page.fill("#dir-password", "x" * 14)
                        page.wait_for_timeout(500)
                    elif interaction == "host":
                        page.locator("button.q-dir__mode").nth(2).click()
                        page.wait_for_timeout(700)
                    page.screenshot(path=str(out / f"{name}-{vp}-{state}.png"))
                    tall = page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
                    page.set_viewport_size({"width": w, "height": min(int(tall) + 40, 9000)})
                    page.wait_for_timeout(400)
                    page.screenshot(path=str(out / f"{name}-{vp}-{state}-full.png"))
                    if logged:
                        problems.append(f"{name}/{state}/{vp}: {logged}")
                    ctx.close()
        browser.close()
    server.shutdown()
    for line in problems:
        print("PROBLEM", line)
    print(f"screenshots in {out}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
