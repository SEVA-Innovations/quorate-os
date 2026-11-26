"""Quorate DOD Desktop (U3): packaged assets and settings stay consistent (tokens, session controls, packaging)."""
import configparser
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
DOD = os.path.join(REPO, "src", "desktop", "dod")
sys.path.insert(0, os.path.join(DOD, "lib"))
sys.path.insert(0, os.path.join(DOD, "tools"))

import gen_colors  # noqa: E402
from quorate_dod_desktop import launch, places  # noqa: E402


def read(*parts):
    return open(os.path.join(DOD, *parts), encoding="utf-8").read()


def kconfig(*parts):
    """Parse a KDE config file into {group: {key: value}} keeping [$i] markers in the group name."""
    groups, cur = {}, None
    for line in read(*parts).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            cur = line
            groups.setdefault(cur, {})
        else:
            k, v = line.split("=", 1)
            groups[cur][k] = v
    return groups


def test_color_schemes_match_tokens():
    assert gen_colors.main(["--check"]) == 0, "run src/desktop/dod/tools/gen_colors.py"
    for name in ("QuorateField.colors", "QuorateFieldDay.colors"):
        text = read("plasma", "color-schemes", name)
        sel = re.search(r"\[Colors:Selection\]\n(?:.*\n)*?BackgroundNormal=(\d+),(\d+),(\d+)", text)
        hexsel = "#%02X%02X%02X" % tuple(int(x) for x in sel.groups())
        assert gen_colors.contrast(hexsel, "#FFFFFF") >= 4.5


def test_session_lock_is_15_minutes_and_immutable():
    g = kconfig("config", "xdg", "kscreenlockerrc")["[Daemon][$i]"]
    assert g["Autolock"] == "true" and float(g["Timeout"]) <= 15 and g["LockGrace"] == "0"
    assert g["LockOnResume"] == "true" and g["RequirePassword"] == "true"


def test_kiosk_restrictions():
    g = kconfig("config", "xdg", "kdeglobals")
    acts = g["[KDE Action Restrictions][$i]"]
    assert acts["action/start_new_session"] == "false" and acts["action/switch_user"] == "false"
    assert acts["ghns"] == "false" and acts["action/lock_screen"] == "true"
    assert g["[KDE]"]["LookAndFeelPackage"] == "org.quorate.dod"
    assert kconfig("config", "xdg", "klipperrc")["[General][$i]"]["KeepClipboardContents"] == "false"
    assert kconfig("config", "xdg", "PlasmaUserFeedback")["[Global][$i]"]["FeedbackLevel"] == "0"


def test_sddm_no_autologin_and_theme():
    g = kconfig("config", "sddm.conf.d", "10-quorate-dod.conf")
    assert g["[Theme]"]["Current"] == "quorate-field"
    assert g["[Autologin]"]["User"] == "" and g["[Users]"]["RememberLastUser"] == "false"
    meta = read("sddm", "quorate-field", "metadata.desktop")
    assert "QtVersion=6" in meta and "MainScript=Main.qml" in meta and "ConfigFile=theme.conf" in meta


def test_sddm_theme_has_consent_gate_and_no_user_list():
    qml = read("sddm", "quorate-field", "Main.qml")
    assert 'property string phase: "notice"' in qml
    assert "userModel" not in qml                      # no user list (RHEL 9 STIG GUI rule)
    assert "sddm.login(" in qml and "function acknowledge()" in qml
    # the form is only reachable through acknowledge()
    assert qml.count('phase = "login"') == 1
    for imp in re.findall(r"^import (\S+)", qml, re.M):
        assert imp in ("QtQuick", "QtQuick.Controls.Basic", "QtQuick.Layouts"), imp


def test_look_and_feel_packages():
    for pid, scheme in (("org.quorate.dod", "QuorateField"), ("org.quorate.dod.light", "QuorateFieldDay")):
        meta = json.loads(read("plasma", "look-and-feel", pid, "metadata.json"))
        assert meta["KPlugin"]["Id"] == pid and meta["X-Plasma-APIVersion"] == "2"
        defaults = read("plasma", "look-and-feel", pid, "contents", "defaults")
        assert "ColorScheme=%s" % scheme in defaults and "name=quorate-field" in defaults
    layout = read("plasma", "look-and-feel", "org.quorate.dod", "contents", "layouts", "org.kde.plasma.desktop-layout.js")
    for w in ("org.kde.plasma.kickoff", "org.kde.plasma.icontasks", "org.kde.plasma.systemtray",
              "org.kde.plasma.digitalclock", "org.quorate.cipher.desktop", "org.quorate.controlcenter.desktop"):
        assert w in layout
    assert '"UTC"' in layout and 'panel.location = "bottom"' in layout
    for f in ("3840x2160.png", "2560x1600.png", "1920x1080.png"):
        for d in ("images", "images_dark"):
            p = os.path.join(DOD, "plasma", "wallpapers", "QuorateField", "contents", d, f)
            assert os.path.getsize(p) > 50000
            w, h = f[:-4].split("x")
            with open(p, "rb") as fh:
                head = fh.read(24)
            assert head[:8] == b"\x89PNG\r\n\x1a\n"
            assert int.from_bytes(head[16:20], "big") == int(w) and int.from_bytes(head[20:24], "big") == int(h)


def test_banner_desktop_file_requests_lock_screen_overlay():
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    cp.read_string(read("applications", "org.quorate.marking.desktop"))
    e = cp["Desktop Entry"]
    assert e["Exec"] == "/usr/libexec/quorate/quorate-marking"           # KWin matches the executable path
    assert "kde_lockscreen_overlay_v1" in e["X-KDE-Wayland-Interfaces"].split(",")
    unit = read("config", "systemd", "user", "quorate-marking.service")
    assert "Restart=always" in unit and "WantedBy=plasma-core.target" in unit
    main = read("marking", "main.cpp")
    assert '"#502B85"' in main and '"#007A33"' in main                 # fail-safe default is CUI, tokens' colors


def test_no_official_insignia_or_classified_levels_in_assets():
    bad = re.compile(r"\b(seal|insignia|eagle|TOP SECRET)\b", re.I)
    for root, _, files in os.walk(DOD):
        for f in files:
            if f.endswith((".svg", ".qml", ".desktop", ".json")):
                text = open(os.path.join(root, f), encoding="utf-8", errors="replace").read()
                assert not bad.search(text), os.path.join(root, f)


def test_spec_first_line_and_sources():
    spec = open(os.path.join(REPO, "rpms", "quorate-desktop-dod.spec"), encoding="utf-8").read()
    first = spec.splitlines()[0]
    assert first == "# quorate-source: src/desktop/dod,src/brand,rpms/LICENSE"
    for p in first.split(":", 1)[1].split(","):
        assert os.path.exists(os.path.join(REPO, p.strip()))


def test_fragment_schema():
    text = open(os.path.join(REPO, "editions", "fragments", "desktop-dod.yaml"), encoding="utf-8").read()
    keys = re.findall(r"^([a-z_]+):", text, re.M)
    allowed = {"area", "editions", "packages", "exclude", "services_enable", "services_disable", "firewall_services",
               "stacks", "kickstart_post", "boot_args", "description", "notes"}
    assert set(keys) <= allowed and "area" in keys
    assert re.search(r"^area: desktop-dod$", text, re.M) and re.search(r"^editions: \[dod-desktop\]$", text, re.M)
    pk = text.split("packages:", 1)[1].split("exclude:", 1)[0]
    for p in ("quorate-desktop-dod", "sddm", "opensc", "pcsc-lite-ccid", "sssd-proxy", "firefox", "okular", "remmina"):
        assert re.search(r"^\s+- %s\b" % re.escape(p), pk, re.M), p


def test_places_merge_keeps_user_entries_and_respects_removal():
    items = places.wanted({"files_webdav": "webdavs://files.d.example/", "files_smb": "smb://q1/cui"})
    base = places.EMPTY.replace("</xbel>", ' <bookmark href="file:///home/a"><title>Home</title></bookmark>\n</xbel>')
    new, added = places.merge(base, items, [])
    assert 'href="webdavs://files.d.example/"' in new and "<ID>quorate-shares</ID>" in new
    assert 'href="file:///home/a"' in new and sorted(added) == ["quorate-files", "quorate-shares"]
    again, _ = places.merge(new, items, [])
    assert again == new
    removed_by_user = base
    kept, _ = places.merge(removed_by_user, items, ["quorate-files", "quorate-shares"])
    assert kept == removed_by_user


def test_launch_resolve(tmp_path):
    p = tmp_path / "urls.json"
    p.write_text(json.dumps({"cipher": "https://cipher.d.example/", "control_center": "javascript:x"}))
    assert launch.resolve("cipher", str(p)) == "https://cipher.d.example/"
    assert launch.resolve("control-center", str(p)) == "https://localhost:9090/quorate"
    assert launch.resolve("files", str(tmp_path / "missing.json")) == "https://files.quorate.internal/"


def test_python_is_39_compatible():
    """EL 9 ships Python 3.9: no match statements, no X | Y types at runtime, future annotations everywhere."""
    libdir = os.path.join(DOD, "lib", "quorate_dod_desktop")
    for f in os.listdir(libdir):
        if f.endswith(".py"):
            src = open(os.path.join(libdir, f), encoding="utf-8").read()
            assert not re.search(r"^\s+match \w+.*:$", src, re.M), f
            if f != "__init__.py" and ("Optional[" in src or "Dict[" in src or "List[" in src):
                assert "from __future__ import annotations" in src, f
    for f in os.listdir(os.path.join(DOD, "libexec")):
        if not os.path.isfile(os.path.join(DOD, "libexec", f)):
            continue  # e.g. __pycache__ left by other tests
        r = subprocess.run([sys.executable, "-m", "py_compile", os.path.join(DOD, "libexec", f)])
        assert r.returncode == 0
