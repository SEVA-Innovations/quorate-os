"""The sleep policy (H1, quorate-hw-power + quorate-hw-power.service): the installer and the server editions never
sleep (logind ignores the lid and the suspend/hibernate keys; systemd-sleep refuses suspend and hibernate), the
desktop editions keep suspend. Written under /run before systemd-logind starts."""
from __future__ import annotations

import configparser
import stat

import pytest

from hwtools import HW, Machine

LOGIND = "/run/systemd/logind.conf.d/90-quorate-sleep.conf"
SLEEP = "/run/systemd/sleep.conf.d/90-quorate-sleep.conf"
LOGIND_KEYS = {"HandleLidSwitch", "HandleLidSwitchExternalPower", "HandleLidSwitchDocked", "HandleSuspendKey",
               "HandleSuspendKeyLongPress", "HandleHibernateKey", "HandleHibernateKeyLongPress", "IdleAction"}
SLEEP_KEYS = {"AllowSuspend", "AllowHibernation", "AllowSuspendThenHibernate", "AllowHybridSleep"}


def ini(m: Machine, path: str) -> configparser.ConfigParser:
    cp = configparser.ConfigParser()
    cp.optionxform = str
    cp.read_string(m.read(path))
    return cp


def assert_no_sleep(m: Machine) -> None:
    logind = ini(m, LOGIND)["Login"]
    assert set(logind) == LOGIND_KEYS and set(logind.values()) == {"ignore"}
    sleep = ini(m, SLEEP)["Sleep"]
    assert set(sleep) == SLEEP_KEYS and set(sleep.values()) == {"no"}
    for f in (LOGIND, SLEEP):
        mode = stat.S_IMODE(m.path(f).stat().st_mode)
        assert mode == 0o644, oct(mode)       # systemd warns about (and may refuse) world-writable settings


@pytest.mark.parametrize("base", ["fedora", "el"])
def test_the_installer_never_sleeps(tmp_path, base):
    m = Machine(tmp_path, base=base, edition="dod-desktop" if base == "el" else "consumer-desktop")
    m.installer()
    r = m.sh("quorate-hw-power", "apply")
    assert r.returncode == 0, r.stderr
    assert_no_sleep(m)
    assert m.read("/run/quorate/hardware/sleep").startswith("never the installer")
    assert "sleep is off: the installer" in r.stdout


@pytest.mark.parametrize("edition,base", [("consumer-server", "fedora"), ("dod-server", "el")])
def test_servers_never_sleep(tmp_path, edition, base):
    m = Machine(tmp_path, base=base, edition=edition)
    m.sh("quorate-hw-power", "apply")
    assert_no_sleep(m)
    assert m.sh("quorate-hw-power", "status").stdout.startswith(f"never {edition}")


@pytest.mark.parametrize("edition,base", [("consumer-desktop", "fedora"), ("dod-desktop", "el")])
def test_desktops_keep_suspend(tmp_path, edition, base):
    m = Machine(tmp_path, base=base, edition=edition)
    m.write(LOGIND, "stale\n")
    m.write(SLEEP, "stale\n")
    r = m.sh("quorate-hw-power", "apply")
    assert r.returncode == 0
    assert not m.path(LOGIND).exists() and not m.path(SLEEP).exists()
    assert m.read("/run/quorate/hardware/sleep").strip() == f"allow {edition}"


def test_the_setting_wins_both_ways(tmp_path):
    desk = Machine(tmp_path / "d", base="fedora", edition="consumer-desktop")
    desk.conf(SLEEP="never")
    desk.sh("quorate-hw-power", "apply")
    assert_no_sleep(desk)
    server = Machine(tmp_path / "s", base="el", edition="dod-server")
    server.conf(SLEEP="allow")
    server.sh("quorate-hw-power", "apply")
    assert not server.path(LOGIND).exists()
    inst = Machine(tmp_path / "i", base="el", edition="dod-server")
    inst.installer()
    inst.conf(SLEEP="bogus")
    inst.sh("quorate-hw-power", "apply")
    assert_no_sleep(inst)


def test_no_edition_keeps_the_system_default(tmp_path):
    m = Machine(tmp_path, base="fedora", edition=None)
    m.sh("quorate-hw-power", "apply")
    assert not m.path(LOGIND).exists()
    assert m.sh("quorate-hw-power", "nonsense").returncode == 2


def test_the_unit_runs_before_logind_everywhere():
    unit = configparser.ConfigParser(strict=False)
    unit.optionxform = str
    unit.read_string((HW / "systemd/quorate-hw-power.service").read_text())
    u = unit["Unit"]
    assert u["DefaultDependencies"] == "no"
    assert "systemd-logind.service" in u["Before"].split() and "sysinit.target" in u["Before"].split()
    assert "Condition" not in "".join(u)          # the program decides: it must run in the installer too
    s = unit["Service"]
    assert s["Type"] == "oneshot" and s["ExecStart"] == "/usr/libexec/quorate/quorate-hw-power apply"
    assert unit["Install"]["WantedBy"] == "sysinit.target"


def test_the_xhci_units():
    boot = (HW / "systemd/quorate-xhci.service").read_text()
    assert "ConditionPathExists=!/.buildstamp" in boot and "Before=display-manager.service" in boot
    assert "ExecStart=/usr/libexec/quorate/quorate-xhci boot" in boot and "WantedBy=multi-user.target" in boot
    recheck = (HW / "systemd/quorate-xhci-recheck.service").read_text()
    assert "[Install]" not in recheck and "quorate-xhci resume --recheck" in recheck
    hook = (HW / "system-sleep/quorate-xhci").read_text()
    assert "pre)  /usr/libexec/quorate/quorate-xhci pre-sleep" in hook
    assert "quorate-xhci resume" in hook and "systemctl --no-block start quorate-xhci-recheck.service" in hook


def test_the_installers_chroot_of_the_new_system_is_left_alone(tmp_path):
    """The package's scriptlet runs inside the installer's chroot, whose /run is the installer's: it must not lift
    the installer's own no-sleep settings because the new system is a desktop."""
    m = Machine(tmp_path, base="fedora", edition="consumer-desktop")
    m.path("/run/install/repo").mkdir(parents=True)
    m.write(LOGIND, "installer's\n")
    m.write(SLEEP, "installer's\n")
    r = m.sh("quorate-hw-power", "apply", "--reload")
    assert r.returncode == 0 and "inside an installation" in r.stderr
    assert m.read(LOGIND) == "installer's\n" and m.read(SLEEP) == "installer's\n"
    m.installer()                                   # the installer's own runtime (also has /run/install): applies
    m.sh("quorate-hw-power", "apply")
    assert_no_sleep(m)
