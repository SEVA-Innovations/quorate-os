"""The hardware report (H1, quorate-hw-report): every section, no serial numbers, the BIOS VRAM advice, the last
resume's kernel messages, firmware load errors; written 0600 to /var/log/quorate/hardware (or /tmp in the
installer), the newest ten kept."""
from __future__ import annotations

import re
import stat
from pathlib import Path

import pytest

from hwtools import Machine, lib


@pytest.fixture
def hw(tmp_path, monkeypatch):
    m = Machine(tmp_path, base="el", edition="dod-desktop")
    monkeypatch.setenv("QUORATE_HW_ROOT", str(tmp_path))
    monkeypatch.setenv("QUORATE_HW_KMSG", str(m.kmsg))
    m.strix_halo()
    gpu = m.dev("0000:c1:00.0")
    (gpu / "mem_info_vram_total").write_text(str(96 << 30))           # 96 GB reserved in the BIOS
    (gpu / "mem_info_gtt_total").write_text(str(16 << 30))
    gc = gpu / "ip_discovery/die/0/GC/0"
    gc.mkdir(parents=True)
    for k, v in (("major", "11"), ("minor", "5"), ("revision", "1")):
        (gc / k).write_text(v + "\n")
    for k, v in (("sys_vendor", "Framework"), ("product_name", "Desktop (AMD Ryzen AI Max 300 Series)"),
                 ("bios_version", "03.04"), ("bios_date", "08/01/2025"), ("product_serial", "SERIAL-SECRET-123"),
                 ("board_serial", "BOARD-SECRET-456"), ("product_uuid", "uuid-secret")):
        m.write(f"/sys/class/dmi/id/{k}", v + "\n")
    m.write("/proc/meminfo", "MemTotal:       32636908 kB\n")
    m.write("/proc/sys/kernel/osrelease", "6.12.0-264.20.1.el10_3.x86_64\n")
    m.write("/sys/power/state", "freeze mem disk\n")
    m.write("/sys/power/mem_sleep", "[s2idle]\n")
    m.write("/run/quorate/hardware/sleep", "allow dod-desktop\n")
    m.usb4(dma="1")
    m.log("amdgpu 0000:c1:00.0: amdgpu: initializing kernel modesetting (IP DISCOVERY 0x1002:0x1586 0xf111:0x000a 0xc1)",
          "amdgpu 0000:c1:00.0: Direct firmware load for amdgpu/gc_11_5_4_pfp.bin failed with error -2",
          "PM: suspend entry (s2idle)", "PM: suspend exit",
          "xhci_hcd 0000:c1:00.4: xHCI host controller not responding, assume dead",
          "xhci_hcd 0000:c1:00.4: HC died; cleaning up")
    return m, lib()


def section(text: str, title: str) -> str:
    return next(part for part in re.split(r"\n===== ", text) if part.startswith(title))


def test_the_report_has_every_section(hw):
    m, q = hw
    text = q.report_text("test")
    for title in ("Machine (DMI: no serial numbers)", "Processor and memory", "Graphics", "PCI devices",
                  "USB controllers (xHCI)", "USB4 / Thunderbolt", "Sleep and the last resume",
                  "Firmware load problems", "Kernel errors", "Quorate hardware services"):
        assert f"===== {title}" in text, title
    assert "6.12.0-264.20.1.el10_3.x86_64" in text and "edition                      dod-desktop" in text
    assert "AMD RYZEN AI MAX+ 395" in text and "0x1a/0x70" in text and "03.04" in text
    assert "GC IP=11.5.1" in text and "vram_total=98304 MiB" in text
    assert "AMD recommends the smallest reservation" in text                  # 96 GB in the BIOS: the advice
    assert "affected by the AMD APU resume problem" in text and "kernel fix (device link): no" in text
    assert "domain0: security=user iommu_dma_protection=1" in text and "authorized=0" in text
    assert "USB4_AUTHORIZE=auto -> protected" in text
    last = section(text, "Sleep and the last resume")
    assert "HC died" in last and "initializing kernel modesetting" not in last
    fw = section(text, "Firmware load problems")
    assert "gc_11_5_4_pfp.bin failed" in fw


def test_no_serial_numbers_or_uuids(hw):
    m, q = hw
    text = q.report_text()
    for secret in ("SERIAL-SECRET", "BOARD-SECRET", "uuid-secret"):
        assert secret not in text


def test_written_private_and_pruned(hw):
    m, q = hw
    paths = [q.write_report(f"r{i}") for i in range(12)]
    folder = m.path("/var/log/quorate/hardware")
    kept = sorted(folder.glob("hardware-report-*.txt"))
    assert len(kept) == 10 and paths[-1] in kept
    assert stat.S_IMODE(paths[-1].stat().st_mode) == 0o600


def test_in_the_installer_it_goes_to_tmp(hw):
    m, q = hw
    m.installer()
    path = q.write_report()
    assert str(path).startswith(str(m.path("/tmp/quorate-hardware")))


def test_the_command_line(hw, capsys, tmp_path):
    m, q = hw
    assert q.report_main(["--quiet"]) == 0
    out = capsys.readouterr().out.strip()
    assert out.endswith(".txt") and m.path("/var/log/quorate/hardware") in Path(out).parents
    assert q.report_main(["--out", str(tmp_path / "here")]) == 0
    assert "Copy it off this machine" in capsys.readouterr().out and list((tmp_path / "here").glob("*.txt"))
    assert q.report_main(["--stdout"]) == 0 and "Quorate hardware report" in capsys.readouterr().out
    assert q.report_main(["--out"]) == 2
    assert q.report_main(["--help"]) == 0


def test_a_machine_without_usb4_or_a_suspend(tmp_path, monkeypatch):
    m = Machine(tmp_path, base="fedora", edition="consumer-server")
    monkeypatch.setenv("QUORATE_HW_ROOT", str(tmp_path))
    monkeypatch.setenv("QUORATE_HW_KMSG", str(m.kmsg))
    text = lib().report_text()
    assert "no USB4/Thunderbolt domain" in text and "(no suspend since this start)" in text
    assert "none in the kernel log" in text
