"""The Control Center and brand: generated files in sync, WCAG AA contrast, Cockpit's CSP rules, offline assets
with licences, fixtures, login branding; and the jsdom suite (tests/ui/run.sh) when Node and jsdom are there."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUORATE = ROOT / "src/cockpit/quorate"
BRANDING = ROOT / "src/cockpit/branding"
OWN_JS = sorted([*QUORATE.glob("*.js"), *QUORATE.glob("ui/*.js"), *QUORATE.glob("pages/*.js")])
FIELD_TYPES = {"toggle", "text", "password", "number", "select", "multiselect", "ip", "cidr", "hostname", "email",
               "list", "table", "info", "warning", "qr", "action", "secret_reveal"}
EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]


def run(*args):
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, cwd=ROOT)


def test_generated_tokens_and_assets_are_up_to_date():
    r = run("src/brand/build-tokens.py", "--check")
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_color_pair_meets_wcag_aa():
    r = run("src/brand/check-contrast.py")
    assert r.returncode == 0, r.stdout


def test_baseline_tokens_kept():
    tokens = json.loads((ROOT / "src/brand/tokens.json").read_text())
    night = tokens["themes"]["consumer-dark"]
    assert (night["bg"], night["accent"], night["accent_2"]) == ("#0B0E14", "#7C5CFF", "#22D3EE")
    assert set(k for k in tokens["classification"] if not k.startswith("_")) == {"UNCLASSIFIED", "CUI"}
    assert set(tokens["editions"]) == set(EDITIONS)


def test_index_html_has_no_inline_code():
    html = (QUORATE / "index.html").read_text()
    for tag in re.findall(r"<script\b[^>]*>", html):
        assert "src=" in tag, f"inline script blocked by Cockpit's CSP: {tag}"
    assert "<style" not in html and " style=" not in html
    assert re.search(r'<script src="\.\./base1/cockpit\.js">', html)
    assert 'type="module" src="main.js"' in html


def test_manifest_needs_no_relaxed_csp():
    manifest = json.loads((QUORATE / "manifest.json").read_text())
    csp = manifest.get("content-security-policy", "")
    assert "unsafe-eval" not in csp and "unsafe-inline" not in csp
    assert manifest["require"]["cockpit"] >= "300"


@pytest.mark.parametrize("path", OWN_JS, ids=lambda p: str(p.relative_to(QUORATE)))
def test_own_code_is_csp_safe_and_offline(path):
    text = path.read_text()
    assert not re.search(r"\beval\(|new Function\(|innerHTML\s*=|setAttribute\(\s*[\"']style", text), path.name
    assert "<style" not in text
    assert not re.search(r"""import\s*\(?\s*["']https?://|from\s+["']https?://""", text), "no code from the internet"


def test_vendor_files_are_offline_with_licences():
    vendor = QUORATE / "vendor"
    for js in vendor.glob("*.js"):
        text = js.read_text()
        assert 'from"preact"' not in text and "from 'preact'" not in text and 'from "preact"' not in text
        assert not re.search(r"""from\s*["']https?://""", text)
    lic = {p.name for p in (vendor / "licenses").iterdir()}
    assert {"preact-LICENSE.txt", "htm-LICENSE.txt", "uqr-LICENSE.txt", "Inter-OFL.txt", "JetBrainsMono-OFL.txt",
            "lucide-LICENSE.txt"} <= lic
    css = (QUORATE / "quorate.css").read_text()
    assert not re.search(r"url\(\s*[\"']?https?:", css), "fonts and images come from the package"
    for font in re.findall(r'url\("([^"]+\.woff2)"\)', css):
        assert (QUORATE / font).is_file(), font


@pytest.mark.parametrize("edition", EDITIONS)
def test_fixtures_cover_the_contract(edition):
    fx = ROOT / "tests/ui/fixtures"
    status = json.loads((fx / f"status-{edition}.json").read_text())
    schema = json.loads((fx / f"schema-{edition}.json").read_text())
    assert {"version", "edition", "base", "arch", "hardware", "done", "modules"} <= set(status)
    assert status["edition"] == edition
    seen = {f["type"] for m in schema["modules"] for f in m["fields"]}
    assert seen == FIELD_TYPES, FIELD_TYPES - seen
    ids = {m["id"] for m in schema["modules"]}
    assert {"system", "storage", "gateway", "network", "remote-access", "identity", "vault", "logins", "ai", "cipher"} <= ids
    if edition.startswith("dod"):
        assert "compliance" in ids
        assert not any(m["id"] == "stacks" for m in schema["modules"]), "no media/game apps on DOD"
    for m in schema["modules"]:
        assert m["group"] in {"Basics", "Storage", "Connect", "People", "Apps", "AI", "Security", "Advanced"}
        for f in m["fields"]:
            assert f["type"] != "password" or "value" not in f, "passwords are never echoed back"


def test_login_branding_lookup_folders():
    base = BRANDING / "quorate"
    for name in ("branding.css", "logo.png", "logo-dod.png", "favicon.ico", "apple-touch-icon.png",
                 "quorate-tokens.css", "quorate-login.css", "quorate-dod.css", "quorate-classification.css",
                 "fonts/inter-latin.woff2", "fonts/Inter-OFL.txt"):
        assert (base / name).is_file(), name
    for edition in ("dod-server", "dod-desktop"):
        css = (BRANDING / f"quorate-{edition}" / "branding.css").read_text()
        assert '@import "quorate-dod.css"' in css and "${VARIANT}" in css
    levels = sorted(p.stem.split("-")[-1] for p in base.glob("quorate-classification-*.css"))
    assert levels == ["CUI", "UNCLASSIFIED"]


@pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
def test_jsdom_suite():
    node_dir = Path(os.environ.get("QUORATE_UI_NODE", "/opt/quorate-dev/ui-node"))
    if not (node_dir / "node_modules/jsdom").is_dir():
        pytest.skip(f"jsdom not installed in {node_dir} (tests/ui/run.sh installs it)")
    r = subprocess.run(["bash", str(ROOT / "tests/ui/run.sh")], capture_output=True, text=True, cwd=ROOT, timeout=300)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
