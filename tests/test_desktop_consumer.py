"""Quorate Desktop look (U2): generated theme files, the widgets' logic, the desktop helpers, specs and fragments.

Standard library + pytest. Node (if present) runs the widgets' Logic.js. Nothing here needs KDE or root.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT / "src/desktop/consumer"
BOOT = ROOT / "src/boot"
sys.path.insert(0, str(DESK / "tools"))
sys.path.insert(0, str(BOOT / "tools"))

import gen_desktop  # noqa: E402
import quorate_art  # noqa: E402


def load_script(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------- generated files
def test_desktop_generated_files_are_in_sync_with_the_tokens():
    stale = [rel for rel, text in gen_desktop.outputs().items()
             if not (DESK / rel).exists() or (DESK / rel).read_text() != text]
    assert not stale, f"run src/desktop/consumer/tools/gen_desktop.py: {stale[:5]}"


def test_boot_generated_files_are_in_sync():
    import gen_boot
    stale = [rel for rel, text in gen_boot.outputs().items()
             if not (BOOT / rel).exists() or (BOOT / rel).read_text() != text]
    assert not stale, f"run src/boot/tools/gen_boot.py: {stale[:5]}"
    assert (ROOT / "rpms/quorate-logos-dod.spec").read_text() == gen_boot.dod_spec()


def test_color_schemes_meet_wcag_aa():
    for name, theme, dark in (("Night", gen_desktop.NIGHT, True), ("Day", gen_desktop.DAY, False)):
        groups = gen_desktop.palette(theme, dark)["groups"]
        for g in ("Colors:Window", "Colors:View", "Colors:Button", "Colors:Header", "Colors:Tooltip", "Colors:Selection"):
            bg = groups[g]["BackgroundNormal"]
            assert quorate_art.contrast(groups[g]["ForegroundNormal"], bg) >= 4.5, (name, g)
            if g != "Colors:Selection":
                assert quorate_art.contrast(groups[g]["ForegroundLink"], bg) >= 4.5, (name, g, "link")
                assert quorate_art.contrast(groups[g]["ForegroundInactive"], bg) >= 4.5, (name, g, "inactive")


def test_kdeglobals_has_every_color_group_once():
    text = (DESK / "xdg/kdeglobals").read_text()
    groups = re.findall(r"^\[([^\n]+)\]$", text, re.M)
    assert len(groups) == len(set(groups)), "duplicate groups"
    for g in ("Colors:Window", "Colors:View", "Colors:Button", "Colors:Selection", "Colors:Header",
              "Colors:Header][Inactive", "Colors:Tooltip", "Colors:Complementary", "WM", "KDE", "Icons", "General"):
        assert g in groups, g
    assert "LookAndFeelPackage=org.quorate.desktop" in text
    assert "AccentColor" not in text            # an accent would override the AA-checked selection colours


def test_plasma_style_frames_have_every_part():
    base = DESK / "plasma/desktoptheme/quorate"
    svgs = sorted(base.rglob("*.svg"))
    assert len(svgs) == 16
    need = {"topleft", "top", "topright", "left", "center", "right", "bottomleft", "bottom", "bottomright",
            "mask-topleft", "mask-center", "hint-top-margin", "hint-left-margin", "hint-right-margin",
            "hint-bottom-margin"}
    for p in svgs:
        root = ET.parse(p).getroot()
        ids = {e.get("id") for e in root.iter() if e.get("id")}
        assert need <= ids, (p, need - ids)
        assert "current-color-scheme" in ids                    # follows Quorate Night / Day
        if not p.relative_to(base).parts[0] == "opaque":
            assert {"shadow-topleft", "shadow-top", "shadow-hint-bottom-margin"} <= ids, p
    meta = json.loads((base / "metadata.json").read_text())
    assert meta["KPlugin"]["Id"] == "quorate" and meta["KPackageStructure"] == "Plasma/Theme"


def test_render_lists_name_existing_sources():
    for lst, base in ((DESK / "render.list", DESK), (BOOT / "render.list", BOOT / "art")):
        rows = [l.split() for l in lst.read_text().splitlines() if l and not l.startswith("#")]
        assert rows
        for svg, out, w, h in rows:
            assert (base / svg).exists(), svg
            assert out.startswith("/") and int(w) >= 0 and int(h) >= 0
    outs = [l.split()[1] for l in (DESK / "render.list").read_text().splitlines() if l and not l.startswith("#")]
    for w, h in quorate_art.WALLPAPER_SIZES:
        assert f"/usr/share/wallpapers/QuorateNight/contents/images/{w}x{h}.png" in outs
        assert f"/usr/share/wallpapers/QuorateDay/contents/images/{w}x{h}.png" in outs


def test_wallpaper_svg_is_well_formed_and_sized():
    for v in ("dark", "light"):
        root = ET.fromstring(quorate_art.wallpaper_svg(2560, 1600, v))
        assert root.get("width") == "2560" and root.get("height") == "1600"
        # every blur works in user space over the whole picture (no clipped glows, see quorate_art)
        for f in root.iter("{http://www.w3.org/2000/svg}filter"):
            if f.find("{http://www.w3.org/2000/svg}feGaussianBlur") is not None:
                assert f.get("filterUnits") == "userSpaceOnUse"


def test_all_json_and_desktop_files_parse():
    for p in list(DESK.rglob("*.json")) + list(BOOT.rglob("*.json")):
        json.loads(p.read_text())
    for p in (DESK / "applications").glob("*.desktop"):
        text = p.read_text()
        assert text.startswith("[Desktop Entry]") and "Exec=/usr/libexec/quorate-desktop/quorate-open" in text


def test_layout_scripts_reference_installed_pieces():
    dock = (DESK / "plasma/layout-templates/org.quorate.dock/contents/layout.js").read_text()
    for name in ("org.kde.plasma.kickoff", "org.kde.plasma.icontasks", "org.quorate.status",
                 "org.kde.plasma.systemtray", "org.kde.plasma.digitalclock", "org.quorate.ControlCenter.desktop"):
        assert name in dock
    assert 'panel.floating = true' in dock and 'panel.lengthMode = "fit"' in dock
    for lnf in ("org.quorate.desktop", "org.quorate.desktop.light"):
        js = (DESK / f"plasma/look-and-feel/{lnf}/contents/layouts/org.kde.plasma.desktop-layout.js").read_text()
        assert 'loadTemplate("org.quorate.dock")' in js and "org.quorate.status" in js


def test_qml_imports_only_known_modules():
    allowed = ("QtQuick", "QtQuick.Layouts", "QtQuick.Controls", "QtQuick.Controls.Basic", "org.kde.kirigami",
               "org.kde.plasma.plasmoid", "org.kde.plasma.core", "org.kde.plasma.components",
               "org.kde.plasma.plasma5support", "org.kde.ksvg")
    for p in DESK.rglob("*.qml"):
        for m in re.findall(r"^import\s+([A-Za-z][\w.]*)", p.read_text(), re.M):
            assert m in allowed, (p, m)
    sddm = (DESK / "sddm/quorate/Main.qml").read_text()
    assert "org.kde" not in sddm                                   # the greeter needs only Qt


# ------------------------------------------------------------------------------------------- the widgets' logic
@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_widget_logic_in_node(tmp_path):
    src = (DESK / "plasma/plasmoids/common/Logic.js").read_text().replace(".pragma library", "")
    sample = (DESK / "summary.sample.json").read_text()
    script = src + f"""
const s = {sample};
const out = {{
  health: health(s, true), unknown: health(null, false), down: health({{health: "down"}}, true),
  counts: counts(s), apps: apps(s).length, appsText: appsText(s), updates: updates(s), ai: ai(s),
  mono: [monogram("Private DNS"), monogram("plex"), monogram("")], cc: controlCenter({{}}, ""), home: home(s),
  reboot: updates({{updates: {{pending: 2, reboot_required: true}}}}), none: updates({{updates: {{pending: 0}}}}),
}};
console.log(JSON.stringify(out));
"""
    f = tmp_path / "t.js"
    f.write_text(script)
    r = json.loads(subprocess.run(["node", str(f)], capture_output=True, text=True, check=True).stdout)
    assert r["health"]["level"] == "ok" and r["unknown"]["level"] == "unknown" and r["down"]["level"] == "error"
    assert r["counts"]["total"] == 12 and r["counts"]["ok"] == 11 and r["counts"]["problems"][0]["name"] == "Monitoring"
    assert r["apps"] == 12 and r["appsText"] == "11 of 12 apps running"
    assert r["updates"]["value"] == "3" and r["updates"]["level"] == "warning"
    assert r["ai"]["value"] == "Ready" and r["ai"]["caption"] == "Qwen3 32B"
    assert r["mono"] == ["PD", "P", "?"]
    assert r["cc"] == "https://localhost:9090/quorate" and r["home"] == "https://home.quorate.home.arpa"
    assert r["reboot"]["value"] == "Restart" and r["none"]["value"] == "Up to date"


# ------------------------------------------------------------------------------------------- desktop helpers
def test_firefox_policies_follow_the_summary(tmp_path):
    sync = load_script(DESK / "libexec/quorate-desktop-sync", "quorate_desktop_sync")
    s = json.loads((DESK / "summary.sample.json").read_text())
    pol = sync.policies(s)["policies"]
    assert pol["DisableTelemetry"] is True and pol["DisableFirefoxStudies"] is True
    mb = pol["ManagedBookmarks"]
    assert mb[0] == {"toplevel_name": "Quorate"}
    assert {"name": "Control Center", "url": "https://localhost:9090/quorate"} in mb
    apps = next(b for b in mb if b.get("name") == "Apps")["children"]
    assert {"name": "Plex", "url": "https://plex.quorate.home.arpa"} in apps
    assert all(a["url"] != "https://home.quorate.home.arpa" for a in apps)     # Home is its own bookmark
    # junk in the summary never reaches the policy
    bad = sync.policies({"services": [{"name": "x", "url": "javascript:alert(1)"}, "nope", {"url": "https://a"}]})
    assert not any(b.get("name") == "Apps" for b in bad["policies"]["ManagedBookmarks"])
    target = tmp_path / "policies.json"
    assert sync.write_if_changed(sync.policies(s), str(target)) is True
    assert sync.write_if_changed(sync.policies(s), str(target)) is False
    shipped = json.loads((DESK / "firefox/policies.json").read_text())
    assert shipped == sync.policies({})                     # the package's default = the sync with no summary


def test_quorate_open_resolves_addresses():
    qo = load_script(DESK / "libexec/quorate-open", "quorate_open")
    s = json.loads((DESK / "summary.sample.json").read_text())
    assert qo.resolve("control-center", None, s) == "https://localhost:9090/quorate"
    assert qo.resolve("home", None, s) == "https://home.quorate.home.arpa"
    assert qo.resolve("app", "jellyfin", s) == "https://jellyfin.quorate.home.arpa"
    assert qo.resolve("home", None, {}) == "http://localhost:3000"
    with pytest.raises(SystemExit):
        qo.resolve("app", "nothing", s)


def test_dolphin_places_added_once(tmp_path, monkeypatch):
    ses = load_script(DESK / "libexec/quorate-desktop-session", "quorate_desktop_session")
    data, cfg = tmp_path / "data", tmp_path / "cfg"
    data.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    xbel = data / "user-places.xbel"
    xbel.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<xbel xmlns:bookmark="http://www.freedesktop.org/standards/'
                    'desktop-bookmarks"><bookmark href="file:///home/a"><title>Home</title><info><metadata owner='
                    '"http://www.kde.org"><ID>1</ID></metadata></info></bookmark></xbel>\n')
    assert ses.main() == 0
    text = xbel.read_text()
    assert text.count("quorate/media") == 1 and text.count("quorate/shares") == 1 and "file:///home/a" in text
    # the person removes one: it stays removed
    xbel.write_text(text.replace("quorate/shares", "gone"))
    assert ses.main() == 0
    assert "quorate/shares" not in xbel.read_text()


# ------------------------------------------------------------------------------------------- packaging
@pytest.mark.parametrize("spec", ["quorate-desktop-consumer", "quorate-logos", "quorate-logos-dod"])
def test_specs_name_their_sources(spec):
    text = (ROOT / f"rpms/{spec}.spec").read_text()
    first = text.splitlines()[0]
    m = re.fullmatch(r"#\s*quorate-source:\s*(.+?)\s*", first)
    assert m, first
    for p in m.group(1).split(","):
        assert (ROOT / p.strip()).exists(), p
    assert "BuildArch:      noarch" in text
    assert "%setup -q -c -T" in text and "tar -xf %{SOURCE0}" in text


def test_logos_provide_what_the_distributions_logos_provide():
    text = (ROOT / "rpms/quorate-logos.spec").read_text()
    for p in ("system-logos", "redhat-logos", "system-logos-httpd", "system-logos(httpd-logo-ng)"):
        assert f"Provides:       {p}" in text, p
    for c in ("fedora-logos", "generic-logos", "almalinux-logos", "rocky-logos"):
        assert f"Conflicts:      {c}" in text, c


def test_fragments_follow_the_schema():
    yaml = pytest.importorskip("yaml")
    keys = {"area", "editions", "description", "owner", "notes", "packages", "exclude", "services_enable",
            "services_disable", "firewall_services", "stacks", "boot_args", "installer_packages", "repos",
            "kickstart_commands", "kickstart_addons", "kickstart_post", "kickstart_post_nochroot"}
    desk = yaml.safe_load((ROOT / "editions/fragments/desktop-consumer.yaml").read_text())
    brand = yaml.safe_load((ROOT / "editions/fragments/branding.yaml").read_text())
    for f in (desk, brand):
        assert set(f) <= keys
    assert desk["editions"] == ["consumer-desktop"]
    assert "sddm" in desk["services_enable"] and "plasma-login-manager" in desk["exclude"]["fedora"]
    assert "quorate-desktop-consumer" in desk["packages"]["fedora"]
    assert brand["packages"]["consumer"][0] == "quorate-logos" and brand["packages"]["dod"][0] == "quorate-logos-dod"
    assert "generic-logos" in brand["exclude"]["common"]
