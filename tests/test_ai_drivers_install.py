"""AI drivers (S7): installs in a dry run - online (vendor repositories), offline (a driver pack), DOD rules,
Secure Boot key enrolment, the unified-memory setting and its rollback, and idempotent applies."""
from __future__ import annotations

import io
import json

from ai_driver_fixtures import machine, make_pack
from coretools import request
from quorate import cli
from quorate.engine import Engine
from quorate.modules import ai_drivers as ad


def apply(ctx, **choices):
    return Engine(ctx).apply(request(ai_drivers=choices), only=["ai-drivers"])


def test_strix_halo_online_install_during_setup(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    assert apply(ctx), "\n".join(ctx.lines)          # a missing XRT is a warning during setup, not a failure
    cmds = ctx.runner.commands
    assert any(c.startswith("dnf -y install mesa-vulkan-drivers vulkan-loader vulkan-tools") for c in cmds)
    assert any(c.startswith("dnf -y install rocm-hip rocm-runtime rocminfo") for c in cmds)
    assert "usermod -aG render,video admin" in cmds
    assert not any("xrt" in c and c.startswith("dnf") for c in cmds)
    assert any("NPU runtime (XRT): not available from the internet" in line for line in ctx.lines)
    conf = (tmp_path / ad.TTM_CONF.lstrip("/")).read_text()
    assert "pages_limit=29360128" in conf and "dracut -f" in cmds                      # 112 GB
    assert "@render  -  memlock  unlimited" in (tmp_path / ad.NPU_LIMITS.lstrip("/")).read_text()
    state = json.loads((tmp_path / ad.STATE.lstrip("/")).read_text())
    assert state["restart_needed"] and state["last_install"]["failed"] == ["xrt"]
    inv = json.loads((tmp_path / ad.INVENTORY.lstrip("/")).read_text())
    assert {i["component"] for i in inv} >= {"rocm", "vulkan"} and inv[0]["source"] in ("fedora", "appstream")
    assert any("Restart the server" in line for line in ctx.lines)


def test_no_internet_and_no_pack_installs_nothing_and_says_so(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    ctx.runner.on("curl", rc=6)
    assert apply(ctx)
    assert not any(c.startswith("dnf") for c in ctx.runner.commands)
    assert any("no internet and no driver pack" in line for line in ctx.lines)


def test_automatic_install_can_be_off(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    assert apply(ctx, auto=False)
    assert not any(c.startswith(("dnf", "usermod")) for c in ctx.runner.commands)
    assert any("automatic install is off" in line for line in ctx.lines)


def test_offline_install_from_a_usb_driver_pack(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora", installed={"rocm-hip": "7.2.2"})
    pack = make_pack(tmp_path / "run/media/admin/QDRIVERS/quorate-driver-pack", "fedora", "x86_64",
                     ["xrt", "rocm", "vulkan"])
    (pack / "keys").mkdir()
    assert apply(ctx, install="offline"), "\n".join(ctx.lines)
    dnf = [c for c in ctx.runner.commands if c.startswith("dnf")]
    assert dnf and all("--disablerepo=*" in c and "--repofrompath=quorate-driver-pack,file:///run/media/admin/"
                       "QDRIVERS/quorate-driver-pack/rpms" in c for c in dnf)
    assert any(c.endswith("install xrt") for c in dnf)
    saved = json.loads((tmp_path / "etc/quorate/setup.json").read_text())["modules"]["ai-drivers"]
    assert "install" not in saved                                  # an explicit install is never saved


def test_a_tampered_pack_is_not_used(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    pack = make_pack(tmp_path / "run/media/admin/QDRIVERS", "fedora", "x86_64", ["xrt", "rocm", "vulkan"])
    (pack / "rpms/xrt-2.25.0-2.fc45.x86_64.rpm").write_bytes(b"fake RPM\n")   # same size, other bytes
    assert not apply(ctx, install="offline")
    assert not any(c.startswith("dnf") for c in ctx.runner.commands)
    assert any("did not pass its check" in line and "checksum does not match" in line for line in ctx.lines)


def test_dod_takes_signed_packs_and_no_internet_by_default(tmp_path):
    ctx = machine(tmp_path, "strix", "el", "dod-server")
    assert apply(ctx), "\n".join(ctx.lines)                        # setup goes on, with a plain warning
    assert not any(c.startswith(("dnf", "curl")) for c in ctx.runner.commands)
    assert any("need a driver pack (none found)." in line for line in ctx.lines)
    ctx2 = machine(tmp_path, "strix", "el", "dod-server")
    assert not apply(ctx2, install="online")
    assert any("DOD editions install drivers from driver packs only" in line for line in ctx2.lines)
    make_pack(tmp_path / "var/lib/quorate/driver-packs/el10-test", "el", "x86_64", ["xrt", "rocm"], release="10.3")
    ctx3 = machine(tmp_path, "strix", "el", "dod-server")
    assert not apply(ctx3, install="offline")
    assert any("not signed" in line for line in ctx3.lines)
    ctx4 = machine(tmp_path, "strix", "el", "dod-server")
    assert not apply(ctx4, install="online", allow_online=True)    # XRT is not online for EL 10.3: a pack
    assert any(c == "dnf -y install epel-release" for c in ctx4.runner.commands)
    inv = json.loads((tmp_path / ad.INVENTORY.lstrip("/")).read_text())
    assert any(i["source"] == "epel" for i in inv)


def test_nvidia_on_fedora_with_secure_boot(tmp_path):
    ctx = machine(tmp_path, "rtx", "fedora", secure_boot=True)
    assert apply(ctx, install="online"), "\n".join(ctx.lines)
    cmds = ctx.runner.commands
    assert any("rpmfusion-nonfree-release-45.noarch.rpm" in c for c in cmds)
    assert any(c.startswith("dnf -y install akmod-nvidia xorg-x11-drv-nvidia-cuda kernel-devel") for c in cmds)
    assert "akmods --force --kernels 7.3.4-300.fc45.x86_64" in cmds
    assert "nvidia-ctk runtime configure --runtime=docker" in cmds and "systemctl restart docker" in cmds
    assert "nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml" in cmds
    repo = (tmp_path / "etc/yum.repos.d/nvidia-container-toolkit.repo").read_text()
    assert "repo_gpgcheck=1" in repo and "https://nvidia.github.io/libnvidia-container/stable/rpm/$basearch" in repo
    state = json.loads((tmp_path / ad.STATE.lstrip("/")).read_text())
    assert state["mok_pending"] == "/etc/pki/akmods/certs/public_key.der"
    # enrol the key: the one-time password goes to mokutil on stdin, back once as `secret`
    result = Engine(ctx).action("ai-drivers", "mok_enroll", {})
    assert result["ok"] and len(result["secret"]) == 8
    call = ctx.runner.find("mokutil", "--import")[0]
    assert call.cmd == ("mokutil", "--import", "/etc/pki/akmods/certs/public_key.der")
    assert call.input == f"{result['secret']}\n{result['secret']}\n" and result["secret"] not in " ".join(call.cmd)
    assert result["secret"] not in json.dumps(Engine(ctx).status())


def test_nvidia_on_almalinux_uses_the_signed_modules(tmp_path):
    ctx = machine(tmp_path, "rtx", "el", "consumer-server", secure_boot=True)
    assert apply(ctx, install="online")
    cmds = ctx.runner.commands
    assert "dnf -y install almalinux-release-nvidia-driver" in cmds
    assert any(c.startswith("dnf -y install nvidia-open-kmod nvidia-driver nvidia-driver-cuda") for c in cmds)
    state = json.loads((tmp_path / ad.STATE.lstrip("/")).read_text())
    assert not state.get("mok_pending")                            # AlmaLinux signs them for Secure Boot


def test_unified_memory_rollback(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    ctx.runner.on("curl", rc=6)
    apply(ctx, install="auto", unified_memory="balanced")      # no internet: only the memory setting
    assert "pages_limit=24379392" in (tmp_path / ad.TTM_CONF.lstrip("/")).read_text()       # 93 GB of 125
    ctx2 = machine(tmp_path, "strix", "fedora")
    result = Engine(ctx2).action("ai-drivers", "memory_rollback", {})
    assert result["ok"] and not (tmp_path / ad.TTM_CONF.lstrip("/")).exists()
    assert list((tmp_path / "etc/modprobe.d").glob("quorate-ttm.conf.quorate-*.bak"))
    assert "dracut -f" in ctx2.runner.commands
    assert json.loads((tmp_path / "etc/quorate/setup.json").read_text())["modules"]["ai-drivers"][
        "unified_memory"] == "kernel"


def test_a_second_apply_on_a_ready_machine_changes_nothing(tmp_path):
    installed = {**{n: "7.2.2" for n in ad.CATALOG["rocm"]["packages"]["fedora"]}, "xrt": "2.25",
                 "mesa-vulkan-drivers": "26", "vulkan-loader": "1", "vulkan-tools": "1", "amd-gpu-firmware": "1"}
    extra = {"usr/share/vulkan/icd.d/radeon_icd.x86_64.json": "{}"}
    ctx = machine(tmp_path, "strix", "fedora", installed=installed, extra=extra)
    ctx.runner.missing.discard("xrt-smi")
    assert apply(ctx)
    snapshot = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
                and p.name not in ("setup.json", "setup.lock", "group")}
    group = tmp_path / "etc/group"
    group.write_text(group.read_text().replace("render:x:105:", "render:x:105:admin")
                     .replace("video:x:39:", "video:x:39:admin"))
    ctx2 = machine(tmp_path, "strix", "fedora", installed=installed)
    ctx2.runner.missing.discard("xrt-smi")
    assert apply(ctx2)
    after = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and "log" not in p.parts
             and p.name not in ("setup.json", "setup.lock", "group")}
    assert after == snapshot
    assert not any(c.startswith(("dnf", "usermod", "dracut")) for c in ctx2.runner.commands)
    assert any("everything needed is in place" in line for line in ctx2.lines)


def test_actions_answer_with_one_json_object(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    out = io.StringIO()
    assert cli.main(["action", "ai-drivers", "install"], ctx=ctx, stdin=io.StringIO('{"source": "online"}'),
                    stdout=out) == 0
    result = json.loads(out.getvalue())
    assert result["values"]["lines"] and any(line.startswith("» Installing") for line in result["values"]["lines"])
    out = io.StringIO()
    assert cli.main(["action", "ai-drivers", "plan"], ctx=ctx, stdin=io.StringIO('{"rocm": false}'), stdout=out) == 0
    plan = json.loads(out.getvalue())["values"]["plan"]
    assert {c["id"]: c for c in plan["components"]}["rocm"]["needed"] is False
    out = io.StringIO()
    assert cli.main(["status"], ctx=ctx, stdin=io.StringIO(""), stdout=out) == 0
    status = json.loads(out.getvalue())["modules"]["ai-drivers"]
    assert status["plan"]["profile"] == "amd-halo" and "facts" in status and status["runtime"]["engines"]


def test_the_provider(tmp_path):
    ctx = machine(tmp_path, "rtx", "fedora")
    engine = Engine(ctx)
    prov = ctx.provider("ai-drivers")
    assert prov is not None and prov.plan(ctx)["profile"] == "nvidia"
    assert prov.status(ctx)["ready"] is False and prov.packs(ctx) == []
    assert engine.module("ai-drivers").order < 60                  # before S3's ai module
