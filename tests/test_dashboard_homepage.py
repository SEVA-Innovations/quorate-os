"""U4: the Homepage dashboard as Quorate writes it - gateway links, service ids, Quorate's theme and app icons
(src/stacks/core/homepage-theme), the DOD classification strips, and the rules for when custom.css is renewed."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

from coretools import request, server
from quorate import stacks
from quorate.engine import Engine

ROOT = Path(__file__).resolve().parents[1]
KNOWN = stacks.discover(ROOT / "src/stacks")
TOKENS = json.loads((ROOT / "src/brand/tokens.json").read_text())


def items(cfg):
    out = {}
    for group in yaml.safe_load(cfg["services.yaml"]):
        for entries in group.values():
            for entry in entries:
                out.update(entry)
    return out


def test_links_use_gateway_names_with_a_domain():
    cfg = stacks.homepage_config([KNOWN["core"], KNOWN["media"], KNOWN["network"]], "192.168.68.10", domain="quorate.home.arpa")
    svc = items(cfg)
    assert svc["Plex"]["href"] == "https://plex.quorate.home.arpa/web"
    assert svc["Plex"]["id"] == "q-plex"
    assert svc["AdGuard Home"]["href"] == "https://adguard.quorate.home.arpa"
    assert svc["Cockpit"]["href"] == "https://192.168.68.10:9090", "the Control Center stays on the server's own address"
    assert "Homepage" not in svc
    # without a domain (gateway off) the links stay on the server's address, as before
    plain = items(stacks.homepage_config([KNOWN["media"]], "192.168.68.10"))
    assert plain["Plex"]["href"] == "http://192.168.68.10:32400/web"


def test_the_theme_files_are_up_to_date():
    r = subprocess.run([sys.executable, "tests/ui/tools/make-homepage-theme.py", "--check"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_theme_settings_and_css():
    theme = stacks.homepage_theme(KNOWN["core"])
    settings = yaml.safe_load(theme["settings.yaml"])
    assert settings["theme"] == "dark" and settings["disableUpdateCheck"] is True
    assert settings["quicklaunch"]["hideInternetSearch"] is True, "works offline"
    css = theme["custom.css"]
    assert css.startswith(stacks.THEME_MARK)
    assert TOKENS["themes"]["consumer-dark"]["bg"] in css and TOKENS["themes"]["consumer-light"]["bg"] in css
    assert not re.search(r"url\(\s*[\"']?https?:", css), "no fonts or images from the internet"
    assert "@import" not in css
    light = stacks.homepage_theme(KNOWN["core"], mode="light")
    assert yaml.safe_load(light["settings.yaml"])["theme"] == "light"
    cfg = stacks.homepage_config([KNOWN["media"]], "h", theme=theme)
    assert cfg["custom.css"] == css and cfg["settings.yaml"] == theme["settings.yaml"]


def test_every_app_has_an_icon():
    css = stacks.homepage_theme(KNOWN["core"])["custom.css"]
    for stack in KNOWN.values():
        for svc in stack.services:
            assert f"#{stacks.homepage_id(svc['name'])} {{" in css, svc["name"]
    assert "#q-cockpit {" in css


def test_dod_theme_marks_the_classification():
    assert stacks.LEVEL_COLORS == {k: v["bg"] for k, v in TOKENS["classification"].items() if not k.startswith("_")}
    cui = stacks.homepage_theme(KNOWN["core"], dod=True)
    assert 'content: "CUI"' in cui["custom.css"] and "Quorate DOD" in cui["settings.yaml"]
    assert TOKENS["themes"]["dod-dark"]["bg"] in cui["custom.css"]
    unclass = stacks.homepage_theme(KNOWN["core"], dod=True, level="unclassified")["custom.css"]
    assert 'content: "UNCLASSIFIED"' in unclass and stacks.LEVEL_COLORS["UNCLASSIFIED"] in unclass
    odd = stacks.homepage_theme(KNOWN["core"], dod=True, level="SECRET")["custom.css"]
    assert 'content: "CUI"' in odd, "anything else is marked CUI (the safe side)"


def test_no_theme_folder_means_no_theme(tmp_path):
    fake = stacks.Stack({"id": "core", "services": []}, tmp_path)
    assert stacks.homepage_theme(fake) == {}
    assert stacks.homepage_theme(None) == {}


def test_setup_writes_the_themed_homepage_and_keeps_a_personal_custom_css(tmp_path):
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(stacks={"media": True})), "\n".join(ctx.lines)
    folder = tmp_path / "srv/appdata/homepage"
    css = (folder / "custom.css").read_text()
    assert css.startswith(stacks.THEME_MARK)
    services = (folder / "services.yaml").read_text()
    assert "https://plex.quorate.home.arpa/web" in services, "the gateway is on by default: links use its names"
    assert "id: q-plex" in services
    assert yaml.safe_load((folder / "settings.yaml").read_text())["title"] == "Quorate"
    # an old Quorate custom.css is renewed on the next Apply ...
    (folder / "custom.css").write_text(stacks.THEME_MARK + " old */\n")
    ctx = server(tmp_path, mounted=True)
    assert Engine(ctx).apply(request(stacks={"media": True}))
    assert (folder / "custom.css").read_text() == css
    # ... but one the person made their own (first line removed) is kept, like every other Homepage file
    (folder / "custom.css").write_text("/* mine */\nbody { color: red; }\n")
    (folder / "services.yaml").write_text("# mine\n")
    ctx = server(tmp_path, mounted=True)
    assert Engine(ctx).apply(request(stacks={"media": True}))
    assert (folder / "custom.css").read_text().startswith("/* mine */")
    assert (folder / "services.yaml").read_text() == "# mine\n"


def test_dod_setup_uses_the_classification_level(tmp_path):
    ctx = server(tmp_path, edition="dod-server")
    (tmp_path / "etc/quorate").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/quorate/classification.json").write_text('{"level": "UNCLASSIFIED"}')
    assert Engine(ctx).apply(request()), "\n".join(ctx.lines)
    css = (tmp_path / "srv/appdata/homepage/custom.css").read_text()
    assert 'content: "UNCLASSIFIED"' in css


def test_gateway_off_keeps_the_server_address(tmp_path):
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(stacks={"media": True}))
    ctx = server(tmp_path, mounted=True)
    assert Engine(ctx).apply(request(gateway={"enabled": False}, stacks={"media": True})), "\n".join(ctx.lines)
    # Homepage's files are only written when missing: a new one follows the gateway's state from before this apply
    (tmp_path / "srv/appdata/homepage/services.yaml").unlink()
    ctx = server(tmp_path, mounted=True)
    assert Engine(ctx).apply(request(stacks={"media": True}))
    services = (tmp_path / "srv/appdata/homepage/services.yaml").read_text()
    assert "plex.quorate.home.arpa" not in services and ":32400/web" in services
