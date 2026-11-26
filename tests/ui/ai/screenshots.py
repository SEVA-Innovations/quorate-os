#!/usr/bin/python3
"""Screenshots of the AI page (owner S3): consumer and DOD, desktop and phone, with the sheet's three tabs and a new
API key. Uses U1's harness (tests/ui/harness/serve.py: the fake cockpit and Cockpit's CSP) and answers the ai /
ai-models status and actions from tests/ui/ai/fixtures.json (made from the modules by make-fixtures.py).

  python3 tests/ui/ai/screenshots.py [--out /opt/quorate-dev/shots/quorate2/ai]

Fails when the page logs an error or breaks the Content-Security-Policy.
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

THEMES = {"consumer-dark": "edition=consumer-server&theme=auto", "dod-dark": "edition=dod-server&theme=auto&consent=1"}
VIEWPORTS = {"desktop": (1440, 900, 1), "phone": (390, 844, 2)}
HW = {"machine": "Ryzen AI Max+ 395", "codename": "Strix Halo", "memory_gb": 123.4, "gpu_memory_gb": 123.0,
      "npu_name": "XDNA 2"}
WRAP = """
(() => {
  const TOOL = "/usr/libexec/quorate/quorate-setup";
  const ed = new URLSearchParams(location.search).get("edition") || "consumer-server";
  const fx = window.__AI_FX[ed];
  const later = (value, ms) => { const p = new Promise((r) => setTimeout(() => r(value), ms)); p.stream = () => p;
    p.input = () => p; p.close = () => {}; return p; };
  let real;
  Object.defineProperty(window, "cockpit", { configurable: true, get() { return real; }, set(v) {
    const spawn = v.spawn.bind(v);
    v.spawn = (args, opts) => {
      if (args[0] === TOOL && args[1] === "status") {
        const p = spawn(args, opts).then((s) => { const j = JSON.parse(s); Object.assign(j.modules, fx.modules);
          j.state = Object.assign(j.state || {}, fx.state); j.hardware = Object.assign(j.hardware || {}, window.__AI_HW);
          return JSON.stringify(j); });
        p.stream = () => p; p.input = () => p; p.close = () => {};
        return p;
      }
      if (args[0] === TOOL && args[1] === "action" && (args[2] === "ai" || args[2] === "ai-models")) {
        return later(JSON.stringify(fx.actions[args[3]] || { ok: true, message: "Done." }), 260);
      }
      return spawn(args, opts);
    };
    real = v;
  } });
})();
"""


class Run:
    def __init__(self, browser, base, out, name, viewport, fixtures):
        w, h, dsf = VIEWPORTS[viewport]
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf, reduced_motion="reduce")
        self.page = self.ctx.new_page()
        self.base, self.out, self.prefix, self.n = base, out, f"{name}-{viewport}", 0
        self.problems: list[str] = []
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                  "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")
        self.page.add_init_script(f"window.__AI_FX = {json.dumps(fixtures)}; window.__AI_HW = {json.dumps(HW)};")
        self.page.add_init_script(WRAP)

    def open(self, query):
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{query}&pages=home,wizard,ai&reset=1#/ai")
        self.page.wait_for_selector(".ai-page", timeout=15000)
        self.page.wait_for_timeout(900)

    def shot(self, label, full=False):
        self.n += 1
        path = self.out / f"{self.prefix}-{self.n:02d}-{label}.png"
        self.page.wait_for_timeout(300)
        self.page.screenshot(path=str(path), full_page=full)
        return path

    def click(self, name, wait=600):
        self.page.get_by_role("button", name=name, exact=False).first.click()
        self.page.wait_for_timeout(wait)

    def tab(self, name, wait=700):
        self.page.get_by_role("tab", name=name).click()
        self.page.wait_for_timeout(wait)


def flow(r: Run, query: str, dod: bool, phone: bool):
    r.open(query)
    r.shot("page", full=True)
    r.page.get_by_role("button", name="Add a model").first.click()
    r.page.wait_for_timeout(900)
    r.shot("add-usb" if dod else "add-catalogue")
    if not dod:
        r.tab("USB drive", 900)
        r.click("Check it", 700)
        r.shot("add-usb")
    r.tab("Hugging Face")
    if not dod:
        r.page.locator("#ai-hf-url").fill("https://huggingface.co/ggml-org/Qwen3.8-27B-GGUF")
        r.click("Check", 900)
    r.shot("add-hf")
    if phone:
        return
    r.page.keyboard.press("Escape")
    r.page.wait_for_timeout(400)
    r.click("New key")
    r.page.locator("#ai-key-label").fill("Phone")
    r.click("Make the key", 800)
    r.click("Show the key", 400)
    r.shot("new-key")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/ai")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fixtures = json.loads((HERE / "fixtures.json").read_text())
    server, port = start(0)
    base = f"http://127.0.0.1:{port}"
    problems, count = [], 0
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        for name, query in THEMES.items():
            for viewport in VIEWPORTS:
                r = Run(browser, base, out, name, viewport, fixtures)
                flow(r, query, name.startswith("dod"), viewport == "phone")
                problems += [f"{r.prefix}: {x}" for x in r.problems]
                count += r.n
                r.ctx.close()
        browser.close()
    server.shutdown()
    print(f"{count} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
