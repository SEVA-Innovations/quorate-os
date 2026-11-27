"""USB4 / Thunderbolt authorization (H1): the udev rule and quorate-usb4-authorize, as on the installed system, in the
initramfs and in the installer, with a fake sysfs (QUORATE_HW_ROOT). The policy: consumer editions and the Fedora
installer authorize every device; DOD editions and the EL installer only with the kernel's DMA protection, otherwise
the journal says how; USB4_ALLOW always; manual never by itself."""
from __future__ import annotations

import re

import pytest

from hwtools import HW, Machine, lib


def authorized(dev) -> str:
    return (dev / "authorized").read_text().strip()


@pytest.mark.parametrize("edition,base,dma,expect", [
    ("consumer-server", "fedora", "0", "1"),       # consumer: every device, DMA protection or not
    ("consumer-desktop", "fedora", "1", "1"),
    ("dod-server", "el", "1", "1"),                # DOD: with DMA protection
    ("dod-desktop", "el", "0", "0"),               # DOD without it: not authorized
])
def test_the_edition_policy(tmp_path, edition, base, dma, expect):
    m = Machine(tmp_path, base=base, edition=edition)
    dev, = m.usb4(dma=dma)
    r = m.sh("quorate-usb4-authorize", str(dev))
    assert r.returncode == 0, r.stderr
    assert authorized(dev) == expect
    log = m.kernel_log()
    if expect == "1":
        assert re.search(r"^<5>quorate-usb4: authorized 0-1 \(ACME USB4 NVMe enclosure, id d0000000-01-", log, re.M)
        assert "authorized 0-1" in m.read("/run/quorate/hardware/usb4")
    else:
        assert "<4>quorate-usb4: 0-1 (ACME USB4 NVMe enclosure" in log and "is NOT authorized" in log
        # the message says why and exactly how to authorize it (bolt or sysfs) and how to allow it for good
        assert "DMA protection (IOMMU)" in log and "sudo boltctl authorize d0000000-01-" in log
        assert "/sys/bus/thunderbolt/devices/0-1/authorized" in log and "USB4_ALLOW" in log
        assert "blocked 0-1" in m.read("/run/quorate/hardware/usb4")


@pytest.mark.parametrize("base,dma,expect", [("fedora", "0", "1"), ("el", "0", "0"), ("el", "1", "1")])
def test_the_installer_follows_its_base(tmp_path, base, dma, expect):
    """In the installer the base decides (the Master's installers carry a Server edition's identity)."""
    m = Machine(tmp_path, base=base, edition="consumer-desktop" if base == "el" else "dod-server")
    m.installer()
    dev, = m.usb4(dma=dma)
    m.sh("quorate-usb4-authorize", str(dev))
    assert authorized(dev) == expect
    assert m.sh_lib("qhw_installer && echo yes") == "yes"


def test_the_installer_is_found_by_its_boot_line_too(tmp_path):
    m = Machine(tmp_path, base="el")
    m.write("/proc/cmdline", "vmlinuz inst.stage2=hd:LABEL=Quorate-2-Master-x86_64 inst.ks=hd:LABEL=x:/ks/dod.ks quiet\n")
    assert m.sh_lib("qhw_installer && echo yes") == "yes"
    m.write("/proc/cmdline", "vmlinuz root=UUID=1 ro quiet\n")
    assert m.sh_lib("qhw_installer || echo no") == "no"


def test_settings_override_the_edition(tmp_path):
    m = Machine(tmp_path, base="el", edition="dod-server")
    m.conf(USB4_AUTHORIZE="all")
    dev, = m.usb4(dma="0")
    m.sh("quorate-usb4-authorize", str(dev))
    assert authorized(dev) == "1"
    m2 = Machine(tmp_path / "b", base="fedora", edition="consumer-server")
    m2.conf(USB4_AUTHORIZE="manual")
    dev2, = m2.usb4(dma="1")
    m2.sh("quorate-usb4-authorize", str(dev2))
    assert authorized(dev2) == "0" and "waits for an administrator (USB4_AUTHORIZE=manual)" in m2.kernel_log()


def test_allowed_ids_are_authorized_whatever_the_policy(tmp_path):
    m = Machine(tmp_path, base="el", edition="dod-desktop")
    a, b = m.usb4(dma="0", devices=("1", "301"))
    uid = (a / "unique_id").read_text().strip()
    m.write("/etc/quorate/hardware.conf", f'USB4_AUTHORIZE=manual  # admin only\nUSB4_ALLOW="other-id {uid}"\n')
    for d in (a, b):
        m.sh("quorate-usb4-authorize", str(d))
    assert authorized(a) == "1" and authorized(b) == "0"
    assert "listed in USB4_ALLOW" in m.kernel_log()


@pytest.mark.parametrize("security", ["none", "dponly", "usbonly", "nopcie", ""])
def test_nothing_to_do_without_user_or_secure_security(tmp_path, security):
    m = Machine(tmp_path, base="fedora", edition="consumer-server")
    dev, = m.usb4(security=security)
    m.sh("quorate-usb4-authorize", str(dev))
    assert authorized(dev) == "0" and m.kernel_log() == ""


def test_secure_level_is_authorized_like_user(tmp_path):
    m = Machine(tmp_path, base="fedora", edition="consumer-desktop")
    dev, = m.usb4(security="secure")
    m.sh("quorate-usb4-authorize", str(dev))
    assert authorized(dev) == "1"


def test_an_authorized_device_and_bad_arguments_are_left_alone(tmp_path):
    m = Machine(tmp_path, base="fedora", edition="consumer-server")
    dev, = m.usb4()
    (dev / "authorized").write_text("1\n")
    assert m.sh("quorate-usb4-authorize", str(dev)).returncode == 0 and m.kernel_log() == ""
    assert m.sh("quorate-usb4-authorize").returncode == 0
    assert m.sh("quorate-usb4-authorize", str(tmp_path / "nothing")).returncode == 0
    assert m.kernel_log() == ""


def test_a_refused_write_is_logged_as_an_error(tmp_path):
    m = Machine(tmp_path, base="fedora", edition="consumer-server")
    dev, = m.usb4()
    (dev / "authorized").chmod(0o444)
    import os
    if os.geteuid() == 0:
        pytest.skip("root writes read-only files")
    m.sh("quorate-usb4-authorize", str(dev))
    assert "<3>quorate-usb4: could not authorize 0-1" in m.kernel_log()


def test_the_conf_parser_takes_quotes_comments_and_the_last_value(tmp_path):
    m = Machine(tmp_path, base="fedora", edition="consumer-server")
    m.write("/etc/quorate/hardware.conf", "# USB4_AUTHORIZE=manual\n USB4_AUTHORIZE = 'protected' # x\n"
                                          "SLEEP=\"never\"\nSLEEP=allow\nXHCI_RESUME_FIX=\n")
    assert m.sh_lib("qhw_conf USB4_AUTHORIZE auto") == "protected"
    assert m.sh_lib("qhw_conf SLEEP auto") == "allow"
    assert m.sh_lib("qhw_conf XHCI_RESUME_FIX auto") == "auto"
    assert m.sh_lib("qhw_conf MISSING dflt") == "dflt"


@pytest.mark.parametrize("installer", [False, True])
@pytest.mark.parametrize("base", ["fedora", "el"])
@pytest.mark.parametrize("edition", ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop", None])
@pytest.mark.parametrize("setting", ["auto", "all", "protected", "manual", "bogus"])
def test_the_shell_and_python_policies_agree(tmp_path, monkeypatch, installer, base, edition, setting):
    """The initramfs/udev side (sh) and the report/Control Center side (Python) must say the same."""
    m = Machine(tmp_path, base=base, edition=edition)
    m.installer(installer)
    m.conf(USB4_AUTHORIZE=setting)
    monkeypatch.setenv("QUORATE_HW_ROOT", str(tmp_path))
    hw = lib()
    assert m.sh_lib("qhw_usb4_policy") == hw.usb4_policy()
    assert m.sh_lib("qhw_base") == hw.base()
    assert m.sh_lib("qhw_edition") == hw.edition()


def test_the_udev_rule():
    rule = (HW / "udev/90-quorate-usb4.rules").read_text()
    lines = [x for x in rule.splitlines() if x and not x.startswith("#")]
    assert lines[:4] == ['ACTION!="add", GOTO="quorate_usb4_end"', 'SUBSYSTEM!="thunderbolt", GOTO="quorate_usb4_end"',
                         'ENV{DEVTYPE}!="thunderbolt_device", GOTO="quorate_usb4_end"',
                         'ATTR{authorized}!="0", GOTO="quorate_usb4_end"']
    assert lines[4] == 'RUN+="/usr/libexec/quorate/quorate-usb4-authorize %S%p"'
    assert lines[5] == 'LABEL="quorate_usb4_end"'


def test_the_shell_programs_use_only_what_the_initramfs_has():
    """quorate-hw-lib.sh and quorate-usb4-authorize run in dracut's initramfs: the shell, cat and mkdir only."""
    for f in (HW / "lib/quorate-hw-lib.sh", HW / "libexec/quorate-usb4-authorize"):
        code = "\n".join(x.split("#", 1)[0] for x in f.read_text().splitlines() if not x.lstrip().startswith("#"))
        for tool in ("sed", "awk", "grep", "tr", "cut", "logger", "python", "boltctl ", "udevadm", "readlink"):
            assert not re.search(rf"(^|[|;&$( ]){re.escape(tool)}\b", code.replace("boltctl authorize", "")), (f, tool)
