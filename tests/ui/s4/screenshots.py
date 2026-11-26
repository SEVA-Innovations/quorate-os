#!/usr/bin/python3
"""Screenshots of the Compliance and Files pages (S4), through U1's harness (fake cockpit, Cockpit's CSP), with the
fixtures made by tests/ui/s4/make-fixtures.py and the actions those pages call answered from them.

  python3 tests/ui/s4/screenshots.py [--out DIR] [--only dod-dark,...]

Writes PNGs to /opt/quorate-dev/shots/quorate2/compliance/ (never into the repository); fails on console errors
or CSP violations.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness"))
from serve import start  # noqa: E402

SETS = {
    "dod-dark": ("dod-server", "dark", ["compliance", "files"]),
    "dod-light": ("dod-server", "light", ["compliance", "files"]),
    "dod-desktop-dark": ("dod-desktop", "dark", ["compliance"]),
    "consumer-dark": ("consumer-server", "dark", ["files"]),
}
VIEWPORTS = {"desktop": (1440, 900, 1), "phone": (390, 844, 2)}
PAGES = "home,wizard,compliance,files"

INIT = """
(() => {
  const S4 = %s;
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
        if (args[0] === TOOL && args[1] === "action" && Object.prototype.hasOwnProperty.call(S4, args[3])) {
          window.__calls && window.__calls.push(args);
          return proc(S4[args[3]]);
        }
        return spawn(args, opts);
      };
      real = v;
    },
  });
})();
"""


def fulfil(body: str):
    def handler(route, request):
        route.fulfill(status=200, content_type="application/json", body=body)
    return handler


def actions(edition: str) -> dict:
    out = {"usage": {"ok": True, "values": {"usage": {"cui-users": 418_000_000_000, "cipher-analysts": 96_400_000_000,
                                                      "family": 1_250_000_000_000, "guests": 3_100_000_000}}}}
    m = HERE / f"matrix-{edition}.json"
    if m.exists():
        matrix = json.loads(m.read_text())
        out["matrix"] = {"ok": True, "message": "", "values": {"matrix": matrix}}
        sys.path.insert(0, str(HERE.parents[2] / "src"))
        from quorate.modules import _compliance_notices as n
        out["notice_templates"] = {"ok": True, "values": {"templates": {
            "cui": {"title": n.TITLES["cui"], "text": n.CUI}, "dod": {"title": n.TITLES["dod"], "text": n.DOD}}}}
        out["usb_devices"] = {"ok": True, "values": {"devices": [
            {"id": 1, "target": "allow", "usb_id": "1d6b:0002", "name": "xHCI Host Controller", "interfaces": "09:00:00",
             "smart_card": False},
            {"id": 2, "target": "allow", "usb_id": "076b:3031", "name": "OMNIKEY 3x21 smart card reader",
             "interfaces": "0b:00:00", "smart_card": True},
            {"id": 3, "target": "block", "usb_id": "0781:5583", "name": "SanDisk Ultra Fit", "interfaces": "08:06:50",
             "smart_card": False}]}}
        out["export_report"] = {"ok": True, "message": "Report written to /var/lib/quorate/compliance/reports/"
                                "20261126-104455: evidence for your assessment, not a certification.",
                                "values": {"report": {"html": "/var/lib/quorate/compliance/reports/20261126-104455/"
                                                              "report.html"}, "html": "<html></html>", "csv": "a,b\n"}}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/compliance")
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
        for name, (edition, theme, pages) in SETS.items():
            if only and name not in only:
                continue
            status = json.loads((HERE / f"status-{edition}.json").read_text())
            for vp, (w, h, dsf) in VIEWPORTS.items():
                ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf,
                                          reduced_motion="reduce")
                page = ctx.new_page()
                logged = []
                page.on("console", lambda m, logged=logged: m.type in ("error",) and logged.append(m.text))
                page.on("pageerror", lambda e, logged=logged: logged.append(f"pageerror: {e}"))
                page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                     "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
                page.add_init_script(INIT % json.dumps(actions(edition)))
                page.route(f"**/fixtures/status-{edition}.json", fulfil(json.dumps(status)))
                for pg in pages:
                    url = (f"{base}/cockpit/quorate/index.html?edition={edition}&theme={theme}&consent=1&reset=1"
                           f"&pages={PAGES}&view={pg}#/{pg}")
                    page.goto(url)
                    try:
                        page.wait_for_selector(f".q-{'cmp' if pg == 'compliance' else 'files'}", timeout=30000)
                    except Exception:
                        print("did not render:", url, logged, page.inner_text("body")[:400])
                        raise
                    page.wait_for_timeout(1400)
                    page.screenshot(path=str(out / f"{name}-{vp}-{pg}.png"))
                    tall = page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
                    page.set_viewport_size({"width": w, "height": min(int(tall) + 40, 9000)})
                    page.wait_for_timeout(400)
                    page.screenshot(path=str(out / f"{name}-{vp}-{pg}-full.png"))
                    page.set_viewport_size({"width": w, "height": h})
                    page.wait_for_timeout(300)
                    if pg == "compliance" and vp == "desktop":
                        page.click("button.q-cmp__key:has-text('Not met')")
                        page.wait_for_timeout(500)
                        page.locator(".q-cmp__filters").scroll_into_view_if_needed()
                        page.screenshot(path=str(out / f"{name}-{vp}-{pg}-matrix-notmet.png"))
                        page.click("button:has-text('USB devices')")
                        page.wait_for_timeout(600)
                        page.screenshot(path=str(out / f"{name}-{vp}-{pg}-usb.png"))
                        page.keyboard.press("Escape")
                if logged:
                    problems.append(f"{name}/{vp}: {logged}")
                ctx.close()
        browser.close()
    server.shutdown()
    for line in problems:
        print("PROBLEM", line)
    print(f"screenshots in {out}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
