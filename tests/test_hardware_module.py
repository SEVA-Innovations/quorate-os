"""The `hardware` setup module (H1): Setup > Advanced > Sleep and USB devices in the Control Center. Dry runs: the
form per edition, the settings file it writes (comments kept), what it runs, the report button, and the NIST SP
800-171 3.8.7/3.8.8 claims on DOD (USBGuard does not see PCIe-tunnelled USB4 storage)."""
from __future__ import annotations

import json

import pytest

from coretools import ROOT
from quorate.context import Context
from quorate.errors import SetupError
from quorate.modules import _compliance_matrix as matrix
from quorate.modules.hardware import CONF, POWER, REPORT, XHCI, Hardware, parse, render
from quorate.runner import FakeRunner

STRIX = {"usb4": [{"name": "domain0", "security": "user", "iommu_dma_protection": "1", "devices": []}],
         "usb4_policy": "protected", "xhci": [{"addr": "0000:c1:00.4", "affected": True, "kernel_fix": False}],
         "gpus": [{"addr": "0000:c1:00.0", "id": "1002:1586", "vram_mib": 98304}], "events": [], "reports": [],
         "sleep": "allow dod-desktop"}


def machine(tmp_path, edition="dod-desktop", base="el", found=None, installed=True):
    runner = FakeRunner()
    runner.on(XHCI, "status", "--json", stdout=json.dumps(found if found is not None else STRIX))
    runner.on(REPORT, "--quiet", stdout="/var/log/quorate/hardware/hardware-report-q-20261126-120000.txt\n")
    ctx = Context.dry(tmp_path, edition=edition, base=base, runner=runner)
    if installed:
        for tool in (POWER, XHCI, REPORT):
            p = ctx.path(tool)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("#!/bin/sh\n")
        ctx.write_file(CONF, (ROOT / "src/hardware/conf/hardware.conf").read_text(), backup=False)
    return ctx


def fields(schema):
    return {f.get("key") or f["type"]: f for f in schema["fields"]}


def test_the_form_on_a_dod_desktop_with_the_amd_usb_problem(tmp_path):
    f = fields(Hardware().schema(machine(tmp_path)))
    assert f["usb4"]["default"] == "auto" and "only with DMA protection" in f["usb4"]["options"][0]["label"]
    assert [o["value"] for o in f["usb4"]["options"]] == ["auto", "all", "protected", "manual"]
    assert f["sleep"]["options"][2]["value"] == "never" and "also the server" in f["sleep"]["help"]
    assert "0000:c1:00.4" in f["xhci"]["help"] and "does not have the fix" in f["xhci"]["help"]
    assert "smallest value" in f["warning"]["label"]                    # 96 GB reserved for the GPU
    assert f["report"]["type"] == "action" and f["report"]["action"] == "report"


def test_the_form_on_a_consumer_server_without_the_problem(tmp_path):
    found = dict(STRIX, xhci=[], gpus=[])
    f = fields(Hardware().schema(machine(tmp_path, "consumer-server", "fedora", found)))
    assert "every device" in f["usb4"]["options"][0]["label"]
    assert "sleep" not in f and "never sleeps" in f["info"]["label"] and "xhci" not in f


def test_not_managed_without_the_package_or_on_the_dgx_layer(tmp_path):
    h = Hardware()
    ctx = machine(tmp_path, installed=False)
    assert fields(h.schema(ctx))["info"]["type"] == "info" and h.status(ctx) == {"managed": False}
    h.apply(ctx, {})
    assert not ctx.runner.commands
    layer = machine(tmp_path / "layer", "consumer-server", "ubuntu-layer")
    assert h.status(layer) == {"managed": False}


def test_apply_writes_the_settings_and_keeps_the_comments(tmp_path):
    ctx = machine(tmp_path)
    Hardware().apply(ctx, {"usb4": "manual", "usb4_allow": " d000-1  d000-2 ", "sleep": "never", "xhci": "recover"})
    text = ctx.read_file(CONF)
    assert "USB4_AUTHORIZE=manual\n" in text and "USB4_ALLOW=d000-1 d000-2\n" in text
    assert "SLEEP=never\n" in text and "XHCI_RESUME_FIX=recover\n" in text
    assert "#   protected  only when the kernel's DMA protection" in text           # the comments stay
    cmds = ctx.runner.commands
    assert f"{POWER} apply --reload" in cmds
    assert "udevadm trigger --subsystem-match=thunderbolt --action=add" in cmds and "dracut -f" in cmds
    assert f"{XHCI} boot" in cmds


def test_apply_again_changes_nothing_and_skips_the_initramfs(tmp_path):
    ctx = machine(tmp_path)
    h = Hardware()
    h.apply(ctx, {"usb4": "protected"})
    ctx.runner.calls.clear()
    h.apply(ctx, {"usb4": "protected"})
    assert "dracut -f" not in ctx.runner.commands and f"{XHCI} boot" not in ctx.runner.commands


def test_no_initramfs_without_usb4(tmp_path):
    ctx = machine(tmp_path, found=dict(STRIX, usb4=[]))
    Hardware().apply(ctx, {"usb4": "manual"})
    assert "dracut -f" not in ctx.runner.commands


def test_a_server_keeps_never_sleeping(tmp_path):
    ctx = machine(tmp_path, "dod-server")
    Hardware().apply(ctx, {"sleep": "allow"})                  # not a server's field: ignored
    assert "SLEEP=auto" in ctx.read_file(CONF)


@pytest.mark.parametrize("choices,word", [({"usb4": "maybe"}, "USB4"), ({"usb4_allow": "id;rm"}, "ids"),
                                          ({"sleep": "nap"}, "Sleep"), ({"xhci": "fix"}, "USB after sleep")])
def test_bad_values_are_refused(tmp_path, choices, word):
    with pytest.raises(SetupError, match=word):
        Hardware().apply(machine(tmp_path), choices)


def test_the_report_button(tmp_path):
    out = Hardware().report(machine(tmp_path), {})
    assert out["values"]["path"].endswith(".txt") and "Cockpit > Files" in out["message"]
    with pytest.raises(SetupError, match="not installed"):
        Hardware().report(machine(tmp_path / "x", installed=False), {})


@pytest.mark.parametrize("policy,state", [("manual", "met"), ("protected", "partial"), ("all", "not_met")])
def test_the_removable_media_claims_on_dod(tmp_path, policy, state):
    ctx = machine(tmp_path, found=dict(STRIX, usb4_policy=policy))
    st = Hardware().status(ctx)
    claims = {c["id"]: c for c in st["controls"]}
    assert set(claims) == {"3.8.7", "3.8.8"} and {c["state"] for c in claims.values()} == {state}
    found, unknown = matrix.normalize_claims("hardware", st["controls"])
    assert not unknown and found["3.8.7"][0]["state"] == state


def test_no_claims_without_usb4_or_on_consumer(tmp_path):
    assert Hardware().status(machine(tmp_path, found=dict(STRIX, usb4=[])))["controls"] == []
    assert "controls" not in Hardware().status(machine(tmp_path / "c", "consumer-desktop", "fedora"))


def test_parse_and_render():
    assert parse("USB4_AUTHORIZE = 'manual' # x\nSLEEP=\nJUNK=1\n") == {
        "USB4_AUTHORIZE": "manual", "USB4_ALLOW": "", "SLEEP": "auto", "XHCI_RESUME_FIX": "auto"}
    text = render("# head\nSLEEP=never\nSLEEP=allow\n", {"SLEEP": "auto", "USB4_ALLOW": "a b"})
    assert text == "# head\nSLEEP=auto\nUSB4_ALLOW=a b\n"
    assert render("", {"SLEEP": "never"}).startswith("# Quorate hardware settings")
