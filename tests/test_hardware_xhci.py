"""The AMD APU USB-after-sleep fix (H1, quorate-xhci; kernel.org bug 221073) on a fake Strix Halo: which controllers
are affected (the xHCI in the GPU's PCI device on a Zen 5 APU), legacy interrupts at start on kernels without
amdgpu's device link, the restart of a controller that died after resume, and what is left alone."""
from __future__ import annotations

import json

import pytest

from hwtools import INTEL_CPUINFO, Machine, lib

NO_WAIT = lambda _s: None  # noqa: E731


@pytest.fixture
def hw(tmp_path, monkeypatch):
    m = Machine(tmp_path, base="el", edition="dod-desktop")
    monkeypatch.setenv("QUORATE_HW_ROOT", str(tmp_path))
    monkeypatch.setenv("QUORATE_HW_KMSG", str(m.kmsg))
    return m, lib()


def by_addr(ctrls):
    return {c["addr"]: c for c in ctrls}


def test_only_the_usb_controller_in_the_gpus_pci_device_is_affected(hw):
    m, q = hw
    m.strix_halo()
    c = by_addr(q.xhci_controllers())
    assert c["0000:c1:00.4"]["affected"] and c["0000:c1:00.4"]["gpu"] == "0000:c1:00.0"
    assert not c["0000:c1:00.4"]["kernel_fix"] and c["0000:c1:00.4"]["irq"] == "msi"
    assert c["0000:c1:00.4"]["root_hubs"] == ["usb1", "usb2"] and c["0000:c1:00.4"]["devices"] == ["1-1", "1-1.2"]
    assert not c["0000:c3:00.3"]["affected"]                  # another xHCI, not in the GPU's device
    assert q.resume_fix_mode(c["0000:c1:00.4"]) == "on" and q.resume_fix_mode(c["0000:c3:00.3"]) == "recover"


def test_the_kernels_device_link_means_only_recovery(hw):
    m, q = hw
    m.strix_halo(kernel_fix=True)                              # Linux 7.3 (Fedora 45) links c1:00.4 to c1:00.0
    c = by_addr(q.xhci_controllers())["0000:c1:00.4"]
    assert c["kernel_fix"] and q.resume_fix_mode(c) == "recover"
    assert q.boot(NO_WAIT) == []
    assert m.read("/sys/bus/pci/devices/0000:c1:00.4/msi_bus").strip() == "1"
    assert "amdgpu device link" in m.kernel_log()


def test_not_on_other_processors(tmp_path, monkeypatch):
    m = Machine(tmp_path, base="fedora", edition="consumer-server", cpu=INTEL_CPUINFO)
    monkeypatch.setenv("QUORATE_HW_ROOT", str(tmp_path))
    m.strix_halo()
    q = lib()
    assert not any(c["affected"] for c in q.xhci_controllers())
    older = Machine(tmp_path / "zen4", base="fedora", edition="consumer-server",
                    cpu="processor\t: 0\nvendor_id\t: AuthenticAMD\ncpu family\t: 25\nmodel\t\t: 117\n")
    monkeypatch.setenv("QUORATE_HW_ROOT", str(older.root))
    older.strix_halo()
    assert not any(c["affected"] for c in lib().xhci_controllers())


def test_boot_switches_the_affected_controller_to_legacy_interrupts(hw):
    m, q = hw
    m.strix_halo()
    done = q.boot(NO_WAIT)
    assert [d["controller"] for d in done] == ["0000:c1:00.4"] and done[0]["kind"] == "intx"
    assert m.read("/sys/bus/pci/devices/0000:c1:00.4/msi_bus") == "0"
    # one unbind/bind of that controller (the kernel then requests INTx: no_msi is set)
    assert m.read("/sys/bus/pci/drivers/xhci_hcd/unbind") == "0000:c1:00.4"
    assert m.read("/sys/bus/pci/drivers/xhci_hcd/bind") == "0000:c1:00.4"
    assert m.read("/sys/bus/pci/devices/0000:c3:00.3/msi_bus").strip() == "1"     # the other one untouched
    events = m.json("/var/lib/quorate/hardware/xhci-events.json")
    assert events[-1]["kind"] == "intx" and "legacy interrupts" in m.kernel_log()


def test_boot_waits_with_a_disk_in_use_and_never_runs_in_the_installer(hw):
    m, q = hw
    m.strix_halo()
    m.usb_disk("0000:c1:00.4", "usb2")
    done = q.boot(NO_WAIT)
    assert done[0]["kind"] == "deferred" and "sda" in done[0]["detail"]
    assert not m.path("/sys/bus/pci/drivers/xhci_hcd/unbind").exists()
    assert m.read("/sys/bus/pci/devices/0000:c1:00.4/msi_bus") == "0"          # INTx at its next restart
    m.installer()
    assert q.boot(NO_WAIT) == []


def test_boot_on_legacy_interrupts_already_and_when_off(hw):
    m, q = hw
    m.strix_halo(msi=False)
    assert q.boot(NO_WAIT)[0]["detail"] == "already on legacy interrupts"
    assert not m.path("/sys/bus/pci/drivers/xhci_hcd/unbind").exists()
    m.conf(XHCI_RESUME_FIX="off")
    assert q.boot(NO_WAIT) == []


def test_after_resume_a_controller_the_kernel_said_died_is_restarted(hw):
    m, q = hw
    m.strix_halo(kernel_fix=True)
    m.log("usb 1-1: new full-speed USB device", "xhci_hcd 0000:c1:00.4: HC died; cleaning up")   # before: ignored
    q.pre_sleep()
    assert json.loads(m.read("/run/quorate/hardware/pre-sleep.json"))["controllers"]["0000:c1:00.4"]["devices"]
    reports = []
    assert q.resume(wait=NO_WAIT, report=reports.append) == []                   # nothing new: nothing done
    m.log("PM: suspend entry (s2idle)", "PM: suspend exit",
          "xhci_hcd 0000:c1:00.4: xHCI host not responding to stop endpoint command",
          "xhci_hcd 0000:c1:00.4: xHCI host controller not responding, assume dead",
          "xhci_hcd 0000:c1:00.4: HC died; cleaning up")
    done = q.resume(wait=NO_WAIT, report=reports.append)
    assert done == [{"controller": "0000:c1:00.4", "ok": True,
                     "why": "the kernel said: xHCI host not responding to stop endpoint command"}]
    assert m.read("/sys/bus/pci/drivers/xhci_hcd/bind") == "0000:c1:00.4" and reports == ["resume"]
    assert "USB controller restarted" in m.kernel_log()


def test_without_a_snapshot_the_log_since_the_last_suspend_counts(hw):
    m, q = hw
    m.strix_halo()
    m.log("PM: suspend entry (s2idle)", "xhci_hcd 0000:c1:00.4: HC died; cleaning up",
          "PM: suspend entry (s2idle)", "PM: suspend exit")
    assert q.dead_controllers() == {}
    m.log("xhci_hcd 0000:c3:00.3: HC died; cleaning up")
    assert q.dead_controllers() == {"0000:c3:00.3": "the kernel said: HC died"}   # any xHCI that died is restarted


def test_no_driver_or_no_root_hub_after_resume(hw):
    m, q = hw
    m.strix_halo()
    q.pre_sleep()
    m.unbind("0000:c3:00.3")
    for hub in ("usb1", "usb2"):
        for p in sorted((m.dev("0000:c1:00.4").resolve() / hub).rglob("*"), reverse=True):
            p.rmdir()
        (m.dev("0000:c1:00.4").resolve() / hub).rmdir()
    assert q.dead_controllers() == {"0000:c3:00.3": "no driver after resume",
                                    "0000:c1:00.4": "no root hub after resume"}


def test_a_controller_that_had_no_driver_before_sleep_stays_unbound(hw):
    m, q = hw
    m.strix_halo()
    m.unbind("0000:c3:00.3")                    # unbound on purpose before sleep
    q.pre_sleep()
    assert q.dead_controllers() == {}


def test_the_recheck_finds_an_affected_controller_that_silently_lost_everything(hw):
    m, q = hw
    m.strix_halo()
    q.pre_sleep()
    for d in ("1-1.2", "1-1"):
        (m.dev("0000:c1:00.4").resolve() / "usb1" / d).rmdir()
    assert q.dead_controllers(lost_check=False) == {}
    waits = []
    done = q.resume(recheck=True, wait=waits.append, report=lambda _w: None)
    assert done[0]["why"] == "all 2 USB devices it had before sleep are gone"
    assert 20.0 in waits and 25.0 in waits and len(done) == 1                  # restarted once, not twice


def test_vfio_and_off_are_left_alone(hw):
    m, q = hw
    m.strix_halo()
    m.bind("0000:c3:00.3", "vfio-pci")
    q.pre_sleep()
    m.log("PM: suspend entry (s2idle)", "xhci_hcd 0000:c3:00.3: HC died; cleaning up")
    assert q.dead_controllers() == {}
    assert q.rebind("0000:c3:00.3", "test", NO_WAIT) is False
    m.conf(XHCI_RESUME_FIX="off")
    m.log("xhci_hcd 0000:c1:00.4: HC died; cleaning up")
    assert q.dead_controllers() == {}


def test_a_failed_bind_is_reported(hw):
    m, q = hw
    m.strix_halo()
    drivers = m.path("/sys/bus/pci/drivers/xhci_hcd")
    (drivers / "bind").mkdir()                   # writing to it fails like a refused bind
    m.unbind("0000:c1:00.4")
    assert q.rebind("0000:c1:00.4", "test", NO_WAIT) is False
    assert m.json("/var/lib/quorate/hardware/xhci-events.json")[-1]["kind"] == "failed"
    assert "restart the machine" in m.kernel_log()


def test_the_kernel_log_reader(hw, tmp_path):
    m, q = hw
    m.kmsg.write_text("6,1,10,-;first\n SUBSYSTEM=pci\n DEVICE=+pci:0000:c1:00.4\nbroken line\n"
                      "4,2,20,-;xhci_hcd 0000:c1:00.4: HC died; cleaning up\n")
    assert q.kmsg_records() == [(1, "first"), (2, "xhci_hcd 0000:c1:00.4: HC died; cleaning up")]


def test_the_command_line(hw, capsys):
    m, q = hw
    m.strix_halo()
    assert q.xhci_main(["status", "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert by_addr(st["xhci"])["0000:c1:00.4"]["mode"] == "on" and st["usb4_policy"] == "protected"
    assert st["gpus"][0]["id"] == "1002:1586"
    assert q.xhci_main(["status"]) == 0 and "affected=yes" in capsys.readouterr().out
    assert q.xhci_main([]) == 2 and q.xhci_main(["rebind", "c1:00.4; rm -rf /"]) == 2


def test_a_machine_that_never_sleeps_needs_no_legacy_interrupts(hw):
    m, q = hw
    m.strix_halo()
    m.write("/run/quorate/hardware/sleep", "never dod-server (a server stays awake)\n")
    c = by_addr(q.xhci_controllers())["0000:c1:00.4"]
    assert q.resume_fix_mode(c) == "recover" and q.boot(NO_WAIT) == []
    m.conf(XHCI_RESUME_FIX="on")                    # asked for: done anyway
    assert q.boot(NO_WAIT)[0]["kind"] == "intx"
