#!/usr/bin/python3
"""Screenshots of Home, System, Storage, the notification center and the add-a-drive flow (U4), plus the themed
Homepage dashboard, for consumer-dark, consumer-light and dod-dark at 1440x900 and 390x844.

  python3 tests/ui/dashboard_shots.py [--out DIR] [--only consumer-dark] [--pages home,system] [--no-homepage]

Uses U1's harness (fake cockpit, Cockpit's CSP) with tests/ui/harness/dashboard-host.js added and the dashboard
fixtures (tests/ui/dashboard_fixtures.py). Fails on console errors and CSP violations. The Homepage shots need Docker
and the ghcr.io/gethomepage/homepage:v2 image (skipped when either is missing). Output defaults to
/opt/quorate-dev/shots/quorate2/dashboard/ (never the repository)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE / "harness"))
sys.path.insert(0, str(HERE))
import serve  # noqa: E402
import dashboard_fixtures as fx  # noqa: E402

THEMES = {
    "consumer-dark": "edition=consumer-server&theme=auto",
    "consumer-light": "edition=consumer-server&theme=light",
    "dod-dark": "edition=dod-server&theme=auto&consent=1",
}
VIEWPORTS = {"desktop": (1440, 900, 1), "mobile": (390, 844, 2)}
PAGES = "home,system,storage,wizard"


class Handler(serve.Handler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/cockpit/base1/cockpit.js":
            data = (serve.HERE / "fake-cockpit.js").read_bytes() + b"\n" + (serve.HERE / "dashboard-host.js").read_bytes()
            return self.send_bytes(data, "text/javascript")
        if path.startswith("/stacks/") and path.endswith("/stack.json"):
            f = REPO / "src/stacks" / Path(path).parent.name / "stack.json"
            # cockpit.file().read() gives null for a missing file
            return self.send_bytes(f.read_bytes() if f.is_file() else b"null", "application/json")
        if path.startswith("/fixtures/status-") or path.startswith("/fixtures/summary-"):
            kind, edition = Path(path).stem.split("-", 1)
            data = fx.status(edition) if kind == "status" else fx.summary(edition)
            if data is None:
                return self.send_error(404)
            return self.send_bytes(json.dumps(data).encode(), "application/json")
        return super().do_GET()

    def send_bytes(self, data: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


def start():
    from http.server import ThreadingHTTPServer
    import threading
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


class Run:
    def __init__(self, browser, base, out, name, viewport):
        w, h, dsf = VIEWPORTS[viewport]
        self.ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf, reduced_motion="reduce")
        self.page = self.ctx.new_page()
        self.base, self.out, self.prefix = base, out, f"{name}-{viewport}"
        self.problems: list[str] = []
        self.files: list[Path] = []
        self.page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.add_init_script("document.addEventListener('securitypolicyviolation', e => "
                                  "console.error('CSP violation: ' + e.violatedDirective + ' ' + e.blockedURI))")

    def open(self, query, hash_, extra=""):
        self.n = getattr(self, "n", 0) + 1     # a new query string each time, so the page really loads again
        self.page.goto(f"{self.base}/cockpit/quorate/index.html?{query}&pages={PAGES}&reset=1&n={self.n}{extra}#{hash_}")
        self.page.wait_for_selector(".q-main .q-page, .q-consent", timeout=10000)
        self.page.wait_for_timeout(1600)       # two /proc samples, so the live gauges have values

    def shot(self, label, full=True):
        path = self.out / f"{self.prefix}-{label}.png"
        self.page.wait_for_timeout(200)
        if full:
            size = self.page.viewport_size
            self.page.evaluate("window.scrollTo(0, 0)")
            for _ in range(2):
                height = self.page.evaluate("Math.max(document.documentElement.scrollHeight, document.body.scrollHeight)")
                self.page.set_viewport_size({"width": size["width"], "height": max(size["height"], height)})
                self.page.wait_for_timeout(250)
            self.page.screenshot(path=str(path))
            self.page.set_viewport_size(size)
        else:
            self.page.screenshot(path=str(path))
        self.files.append(path)
        return path

    def close(self):
        self.ctx.close()


def control_center(browser, base, out, only, pages):
    problems, files = [], []
    for name, query in THEMES.items():
        if only and name not in only:
            continue
        for viewport in VIEWPORTS:
            r = Run(browser, base, out, name, viewport)
            for page in pages:
                r.open(query, f"/{page}")
                r.shot(page)
                if page == "home" and viewport == "mobile":
                    r.shot("home-first-screen", full=False)
            if "home" in pages:
                r.open(query, "/home")
                r.page.locator(".q-ntf__bell").click()
                r.page.wait_for_timeout(500)
                r.shot("notifications", full=False)
            if "storage" in pages and not name.startswith("dod"):
                r.open(query, "/storage/add")
                r.page.wait_for_selector(".q-pick__item", timeout=5000)
                r.page.locator(".q-pick__item").first.click()
                r.page.wait_for_timeout(300)
                r.shot("add-drive-1", full=False)
                r.page.get_by_role("button", name="Continue").click()
                r.page.wait_for_timeout(400)
                r.shot("add-drive-2", full=False)
            if "home" in pages and name == "consumer-dark":
                r.open(query, "/home", "&apply=hold")
                r.page.locator(".q-band .q-problem__fix .q-btn").first.click()
                r.page.wait_for_timeout(1200)
                r.shot("fix-restart", full=False)
            problems += [f"{r.prefix}: {x}" for x in r.problems]
            files += r.files
            r.close()
    return problems, files


def homepage(browser, out):
    """Run Homepage (gethomepage) with the configuration Quorate writes and take screenshots."""
    if not shutil.which("docker"):
        print("Homepage: no docker, skipped")
        return []
    image = "ghcr.io/gethomepage/homepage:v2"
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode != 0:
        print(f"Homepage: {image} not pulled, skipped")
        return []
    sys.path.insert(0, str(REPO / "src"))
    from quorate import stacks
    known = stacks.discover(REPO / "src/stacks")
    chosen = [known[i] for i in ("core", "media", "arr", "monitoring", "games")]
    files = []
    for theme, edition, name in (("dark", "consumer", "homepage-dark"), ("light", "consumer", "homepage-light"), ("dark", "dod", "homepage-dod")):
        with tempfile.TemporaryDirectory(prefix="q-homepage-") as tmp:
            cfg = stacks.homepage_config([s for s in chosen if edition == "consumer" or s.id in ("core", "monitoring")],
                                         "192.168.68.10", domain="quorate.home.arpa" if edition == "consumer" else "quorate.internal",
                                         theme=stacks.homepage_theme(known["core"], dod=edition == "dod", mode=theme))
            # no Docker socket in this container: leave out the container status (it would only say "error")
            cfg["services.yaml"] = "\n".join(l for l in cfg["services.yaml"].split("\n")
                                              if not l.strip().startswith(("server:", "container:"))) + "\n"
            for fname, text in cfg.items():
                (Path(tmp) / fname).write_text(text)
            (Path(tmp) / "docker.yaml").write_text("")      # no Docker socket here: the status dots stay grey
            subprocess.run(["chmod", "-R", "a+rwX", tmp], check=True)
            cname = f"q-homepage-shot-{name}"
            subprocess.run(["docker", "rm", "-f", cname], capture_output=True)
            subprocess.run(["docker", "run", "-d", "--name", cname, "-p", "127.0.0.1:3998:3000", "-e",
                            "HOMEPAGE_ALLOWED_HOSTS=127.0.0.1:3998", "-v", f"{tmp}:/app/config", image], check=True, capture_output=True)
            try:
                for _ in range(60):
                    if subprocess.run(["curl", "-fs", "-o", "/dev/null", "http://127.0.0.1:3998/"], capture_output=True).returncode == 0:
                        break
                    time.sleep(1)
                for vp, (w, h, dsf) in VIEWPORTS.items():
                    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=dsf)
                    page = ctx.new_page()
                    page.goto("http://127.0.0.1:3998/")
                    page.wait_for_timeout(3500)
                    path = out / f"{name}-{vp}.png"
                    page.screenshot(path=str(path), full_page=True)
                    files.append(path)
                    ctx.close()
            finally:
                subprocess.run(["docker", "rm", "-f", cname], capture_output=True)
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/opt/quorate-dev/shots/quorate2/dashboard")
    ap.add_argument("--only", default="")
    ap.add_argument("--pages", default="home,system,storage")
    ap.add_argument("--no-homepage", action="store_true")
    ap.add_argument("--homepage-only", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    server, port = start()
    problems, files = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome")
        if not args.homepage_only:
            problems, files = control_center(browser, f"http://127.0.0.1:{port}", out, [x for x in args.only.split(",") if x],
                                             [x for x in args.pages.split(",") if x])
        if not args.no_homepage:
            files += homepage(browser, out)
        browser.close()
    server.shutdown()
    print(f"{len(files)} screenshots in {out}")
    for x in problems:
        print("PROBLEM", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
