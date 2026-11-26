#!/usr/bin/env python3
"""Drive the real Cockpit and the Quorate Control Center in a live-test container (tests/live/run.sh starts it).

  QUORATE_LIVE_PASSWORD=... drive.py --url https://127.0.0.1:19090 --user quorate-test --out DIR [--edition ID]
      [--schema schema.json] [--pages home,wizard,...]

Signs in on Cockpit's login page, turns on administrative access if Cockpit asks for it, opens Quorate, walks
Home -> Setup -> every setup step (#/wizard/<module>) -> "Go through every step" -> every other page, and takes a
screenshot of each. Records every console message of every frame (CSP violations included: an init script reports
each `securitypolicyviolation`), uncaught errors, failed requests and HTTP errors, and the error notices a page
shows. Writes DIR/report.json and DIR/*.png; exit status 1 if a page failed to render or JavaScript failed.
The password comes from the environment only (a throwaway test account made in the container)."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import Error as PwError
from playwright.sync_api import TimeoutError as PwTimeout
from playwright.sync_api import sync_playwright

CSP_HOOK = """
document.addEventListener('securitypolicyviolation', (e) => {
  console.error('CSP-VIOLATION ' + e.violatedDirective + ' blocked=' + (e.blockedURI || '-') + ' at '
                + (e.sourceFile || location.pathname) + ':' + e.lineNumber + ' sample=' + (e.sample || ''));
});
"""
# Error-looking things a page shows (the design system's danger notices and empty states).
ERROR_SELECTORS = ".q-notice--danger, .q-notice--error, .q-empty--error, [role=alert]"
ERROR_WORDS = re.compile(r"could not|did not|failed|problem|error|not found|denied|refused", re.I)


class Recorder:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.where = "start"

    def add(self, kind: str, text: str, **extra) -> None:
        self.events.append({"page": self.where, "kind": kind, "text": text[:2000], **extra})

    def hook(self, page) -> None:
        page.on("console", lambda m: self.add(f"console.{m.type}", m.text, url=(m.location or {}).get("url", ""))
                if m.type in ("error", "warning") or "CSP-VIOLATION" in m.text else None)
        page.on("pageerror", lambda e: self.add("pageerror", str(e)))
        page.on("requestfailed", lambda r: self.add("requestfailed", f"{r.method} {r.url}: {r.failure}")
                if not r.url.startswith("data:") else None)
        page.on("response", lambda r: self.add("http", f"{r.status} {r.request.method} {r.url}")
                if r.status >= 400 else None)


def quorate_frame(page, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        for fr in page.frames:
            if "/quorate/index.html" in fr.url or fr.name.endswith("/quorate"):
                return fr
        time.sleep(0.5)
    return None


def settle(frame, ms=1500) -> None:
    """Wait for the page's skeletons/spinners to go (or give up quietly), then a little more."""
    try:
        frame.wait_for_load_state("networkidle", timeout=8000)
    except (PwTimeout, PwError):
        pass
    end = time.time() + 20
    while time.time() < end:
        try:
            busy = frame.locator(".q-skeleton, .q-spinner, [aria-busy=true]").count()
        except PwError:
            busy = 0
        if not busy:
            break
        time.sleep(0.5)
    time.sleep(ms / 1000)


def visible_errors(frame) -> list[str]:
    out = []
    try:
        for el in frame.locator(ERROR_SELECTORS).all():
            if el.is_visible():
                t = " ".join(el.inner_text().split())
                if t:
                    out.append(t[:400])
        for el in frame.locator(".q-empty, .q-notice").all():
            if el.is_visible():
                t = " ".join(el.inner_text().split())
                if ERROR_WORDS.search(t) and t[:400] not in out:
                    out.append(t[:400])
    except PwError as exc:
        out.append(f"(could not read the page: {exc})")
    return out


def page_title(frame) -> str:
    try:
        h = frame.locator("h1").first
        return " ".join(h.inner_text(timeout=2000).split()) if h.count() else ""
    except (PwError, PwTimeout):
        return ""


def login(page, url: str, user: str, password: str, out: Path, rec: Recorder) -> None:
    rec.where = "login"
    page.goto(url + "/", wait_until="domcontentloaded")
    page.wait_for_selector("#login-user-input", timeout=60000)
    time.sleep(1.5)
    page.screenshot(path=str(out / "00-cockpit-login.png"))
    page.fill("#login-user-input", user)
    page.fill("#login-password-input", password)
    page.click("#login-button")
    try:
        page.wait_for_selector("#main, #topnav, .pf-v6-c-page, .pf-v5-c-page, nav", timeout=60000)
    except PwTimeout:
        page.screenshot(path=str(out / "00-login-failed.png"))
        msg = ""
        try:
            msg = page.locator("#login-error-message, .pf-c-alert, .pf-v6-c-alert, .pf-v5-c-alert").first.inner_text()
        except PwError:
            pass
        raise SystemExit(f"Cockpit sign-in did not finish: {msg}")
    time.sleep(3)


def admin_access(page, password: str, out: Path, rec: Recorder) -> str:
    """Turn on Cockpit's administrative access if the top bar says "Limited access". Returns the state."""
    rec.where = "superuser"
    btn = page.locator("button:has-text('Limited access')")
    try:
        if not btn.count() or not btn.first.is_visible():
            return "administrative (already)"
    except PwError:
        return "unknown"
    btn.first.click()
    time.sleep(1.5)
    dialog = page.locator("[role=dialog]")
    pw = dialog.locator("input[type=password]")
    if pw.count():
        pw.first.fill(password)
        dialog.locator("button:has-text('Authenticate'), button:has-text('Turn on'), button.pf-m-primary").first.click()
    else:
        dialog.locator("button:has-text('Turn on'), button.pf-m-primary").first.click()
    time.sleep(4)
    page.screenshot(path=str(out / "00-admin-access.png"))
    return "administrative (turned on)" if not page.locator("button:has-text('Limited access')").count() else "limited"


def acknowledge_consent(frame, out: Path, name: str) -> bool:
    """The DOD consent gate: screenshot it, then acknowledge it."""
    try:
        gate = frame.locator(".q-consent, [data-consent], .q-consent-gate")
        if not gate.count() or not gate.first.is_visible():
            return False
    except PwError:
        return False
    frame.page.screenshot(path=str(out / f"{name}-consent.png"))
    for label in ("I understand", "I agree", "Acknowledge", "Accept", "OK", "Continue"):
        b = frame.locator(f"button:has-text('{label}')")
        if b.count() and b.first.is_visible():
            b.first.click()
            time.sleep(1.5)
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--edition", default="")
    ap.add_argument("--schema", default="")
    ap.add_argument("--pages", default="")
    ap.add_argument("--walk-steps", type=int, default=40, help="how many Next presses in 'every step'")
    args = ap.parse_args()
    password = os.environ.get("QUORATE_LIVE_PASSWORD", "")
    if not password:
        print("QUORATE_LIVE_PASSWORD is not set", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    modules = []
    if args.schema and Path(args.schema).is_file():
        modules = [m["id"] for m in json.loads(Path(args.schema).read_text()).get("modules", [])]
    rec = Recorder()
    report = {"url": args.url, "edition": args.edition, "pages": [], "steps": [], "walk": []}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, screen={"width": 1440, "height": 1000},
                                  ignore_https_errors=True)
        ctx.add_init_script(CSP_HOOK)
        page = ctx.new_page()
        rec.hook(page)
        login(page, args.url, args.user, password, out, rec)
        report["superuser"] = admin_access(page, password, out, rec)

        def visit(route: str, name: str, kind: str) -> dict:
            rec.where = route
            page.goto(f"{args.url}/quorate#/{route}", wait_until="domcontentloaded")
            frame = quorate_frame(page)
            entry = {"route": route, "file": f"{name}.png"}
            if frame is None:
                entry["error"] = "the Quorate frame did not appear"
                page.screenshot(path=str(out / f"{name}.png"))
                return entry
            try:
                frame.wait_for_selector("#app > *", timeout=30000)
            except PwTimeout:
                entry["error"] = "the Control Center did not render"
            settle(frame)
            if "Administrative access needed" in page_title(frame):
                # Cockpit starts its administrative bridge again after a page load; the Control Center must notice
                # when it is up (no "Check again" press needed).
                for _ in range(30):
                    time.sleep(1)
                    if "Administrative access needed" not in page_title(frame):
                        break
                if "Administrative access needed" in page_title(frame):
                    entry["admin"] = "still asking after 30 s"
                    rec.add("problem", "the Control Center still asks for administrative access 30 s after load")
                else:
                    entry["admin"] = "recovered by itself"
                settle(frame)
            if acknowledge_consent(frame, out, name):
                entry["consent"] = "acknowledged"
                settle(frame)
            # a route change inside the same document does not reload: make sure the hash is the one asked for
            try:
                if not frame.evaluate("location.hash").startswith(f"#/{route}"):
                    frame.evaluate(f"location.hash = '#/{route}'")
                    settle(frame)
            except PwError:
                pass
            entry["title"] = page_title(frame)
            entry["errors_shown"] = visible_errors(frame)
            page.screenshot(path=str(out / f"{name}.png"))
            entry["events"] = sum(1 for e in rec.events if e["page"] == route)
            print(f"  {kind:5} #/{route:28} {entry['title'][:50]:50} shown-errors={len(entry['errors_shown'])}", flush=True)
            return entry

        n = 1
        report["pages"].append(visit("home", f"{n:02d}-home", "page")); n += 1
        report["pages"].append(visit("wizard", f"{n:02d}-setup", "page")); n += 1
        for mid in modules:
            report["steps"].append(visit(f"wizard/{mid}", f"{n:02d}-setup-{mid}", "step")); n += 1
        # "Go through every step": press Next until the review (no Apply: run.sh applies through quorate-setup)
        rec.where = "wizard/all"
        page.goto(f"{args.url}/quorate#/wizard/all", wait_until="domcontentloaded")
        frame = quorate_frame(page)
        if frame is not None:
            settle(frame)
            acknowledge_consent(frame, out, f"{n:02d}-walk")
            for i in range(args.walk_steps):
                title = page_title(frame)
                shot = f"{n:02d}-walk-{i:02d}.png"
                page.screenshot(path=str(out / shot))
                report["walk"].append({"step": i, "title": title, "file": shot, "errors_shown": visible_errors(frame)})
                nxt = frame.locator("button:has-text('Get started'), button:has-text('Continue'), "
                                    "button:has-text('Review'), button:has-text('Next')")
                visible = [b for b in nxt.all() if b.is_visible() and b.is_enabled()
                           and "left off" not in b.inner_text() and "Back to" not in b.inner_text()]
                if title == "Review":
                    break
                if not visible:
                    break
                visible[-1].click()
                settle(frame, 800)
            n += 1
        pages = [x for x in args.pages.split(",") if x] or [
            "apps", "ai", "ai-hardware", "people", "devices", "vault", "logins", "files", "network", "storage",
            "system", "compliance"]
        for pid in pages:
            report["pages"].append(visit(pid, f"{n:02d}-{pid}", "page")); n += 1
        browser.close()
    report["events"] = rec.events
    kinds = {}
    for e in rec.events:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    report["summary"] = {
        "events": kinds,
        "csp_violations": sum(1 for e in rec.events if "CSP-VIOLATION" in e["text"]),
        "pages_with_errors_shown": [x["route"] for x in report["pages"] + report["steps"] if x.get("errors_shown")],
        "pages_not_rendered": [x["route"] for x in report["pages"] + report["steps"] if x.get("error")],
    }
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
    bad = report["summary"]["pages_not_rendered"] or kinds.get("pageerror")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
