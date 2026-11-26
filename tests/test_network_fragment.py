"""S1's build pieces: the network fragment per edition and base (Tailscale moved out of core), the network and
headscale stacks (pinned, behind the gateway), and the schemas the wizard renders."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re

import pytest
import yaml

from netcommon import ROOT, net_server

FRAG = yaml.safe_load((ROOT / "editions/fragments/network.yaml").read_text())
UI_WHEN_KEYS = {"key", "equals", "in", "truthy", "not", "any", "module"}
FIELD_TYPES = {"toggle", "text", "password", "number", "select", "multiselect", "ip", "cidr", "hostname", "email",
               "list", "table", "info", "warning", "qr", "action", "secret_reveal"}


def load_editions():
    loader = importlib.machinery.SourceFileLoader("quorate_editions_s1", str(ROOT / "build/editions.py"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_fragment_by_edition():
    ed = load_editions()
    for edition in ("consumer-server", "consumer-desktop", "dod-server", "dod-desktop"):
        for offline in (False, True):
            p = ed.merge(edition, "x86_64", offline, allow_missing=True)
            assert "network" in p["fragments"]
            dod = edition.startswith("dod")
            assert ("tailscale" in p["packages"]) is not dod and ("tailscaled" in p["services_enable"]) is not dod
            assert {"NetworkManager", "firewalld", "nftables", "dnsmasq"} <= set(p["packages"])
            assert ({"libreswan", "unbound", "nss-tools"} <= set(p["packages"])) is dod
            assert ("network" in p["stacks"]) is not dod
            assert ("headscale" in p["stacks"]) is (offline and not dod)


def test_core_no_longer_carries_tailscale():
    core = (ROOT / "editions/fragments/core.yaml").read_text()
    assert not re.search(r"^\s*-\s*tailscale\b", core, re.M) and "tailscaled]" not in core
    assert FRAG["area"] == "network" and "firewall_services" not in FRAG


def test_stacks_are_pinned_and_behind_the_gateway():
    for stack in ("network", "headscale"):
        compose = yaml.safe_load((ROOT / f"src/stacks/{stack}/compose.yaml").read_text())
        for svc in compose["services"].values():
            assert not svc["image"].endswith(":latest") and ":" in svc["image"]
            assert svc.get("network_mode") == "host" and "ports" not in svc
        meta = json.loads((ROOT / f"src/stacks/{stack}/stack.json").read_text())
        assert meta["module"] == ("network" if stack == "network" else "remote-access")
    adguard = (ROOT / "src/stacks/network/compose.yaml").read_text()
    assert "--web-addr\", \"127.0.0.1:3080\"" in adguard and "0.0.0.0:3080" not in adguard


def check_fields(fields):
    for f in fields:
        assert f["type"] in FIELD_TYPES, f
        assert f.get("key") or f["type"] in ("info", "warning"), f
        when = f.get("when")
        conds = when.get("any") if isinstance(when, dict) and "any" in when else [when] if when else []
        for cond in conds:
            assert set(cond) <= UI_WHEN_KEYS, f
        if f["type"] == "table":
            check_fields(f["columns"])
        if f["type"] in ("select", "multiselect") and f.get("strict", True):
            values = [o["value"] for o in f["options"]]
            if "default" in f and f["type"] == "select":
                assert f["default"] in values, f


@pytest.mark.parametrize("edition,base", [("consumer-server", "fedora"), ("consumer-desktop", "fedora"),
                                          ("dod-server", "el"), ("dod-desktop", "el")])
def test_schemas_render(tmp_path, edition, base):
    from quorate.engine import Engine
    ctx = net_server(tmp_path, edition, base=base)
    mods = {m["id"]: m for m in Engine(ctx).schema()["modules"]}
    for mid in ("network", "firewall", "remote-access"):
        assert mid in mods and "error" not in mods[mid], mods.get(mid)
        check_fields(mods[mid]["fields"])
    dod = edition.startswith("dod")
    assert mods["network"]["default_enabled"] is not dod
    assert mods["network"]["group"] == "Connect" and mods["firewall"]["group"] == "Security"
    keys = {f["key"] for f in mods["network"]["fields"]}
    assert ("vpn" in keys) is not dod and ("adblock" in keys) is not dod and ("forwarders" in keys) is dod


def test_ui_samples_match_the_real_status():
    """tests/ui/network-samples.json (what the page tests and screenshots use) has the keys the modules' status
    really returns: run tests/ui/network_samples.py again when this fails."""
    import shutil
    import sys
    if shutil.which("openssl") is None:
        pytest.skip("needs openssl")
    sys.path.insert(0, str(ROOT / "tests/ui"))
    import network_samples
    stored = json.loads((ROOT / "tests/ui/network-samples.json").read_text())
    for family, edition in (("consumer", "consumer-server"), ("dod", "dod-server")):
        fresh = network_samples.statuses(edition)
        for mid in ("network", "firewall", "remote-access"):
            assert set(fresh[mid]) == set(stored[family]["status"][mid]), (family, mid)
        assert {d["via"] for d in stored[family]["devices"]} <= {"tailscale", "headscale", "ipsec", "lan"}
