"""A realistic dry-run Quorate machine for the Control Center's fixtures (U6, wave 3): the target hardware as
`quorate.hardware.detect` sees it from sample /proc, /sys and lspci text (S7's tests/ai_driver_fixtures.py), on the
small home server of A1's tests (tests/coretools.py: one LAN, an apps disk and a media drive). Every module is the
real one; nothing on this machine is read or changed.

  machine(tmp, edition, kind="strix", drivers_ready=False) -> Context
      kind: strix (Ryzen AI Max+ 395, 128 GB), gorgon (PRO 495, 192 GB), rtx (a PC with an NVIDIA card), gb10, cpu
      drivers_ready: the GPU/NPU packages S7's plan wants are installed (a set-up machine), else a fresh install
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "src", ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import ai_driver_fixtures as adf  # noqa: E402
from coretools import server_runner  # noqa: E402

from quorate.engine import Engine  # noqa: E402

KINDS = {"consumer-server": "strix", "consumer-desktop": "rtx", "dod-server": "gorgon", "dod-desktop": "strix"}
HOSTNAMES = {"consumer-server": "quorate", "consumer-desktop": "quorate-desk", "dod-server": "q-field-01",
             "dod-desktop": "q-field-02"}


def _finish(ctx, root: Path, hostname: str):
    (root / "etc").mkdir(exist_ok=True)
    (root / "etc/hostname").write_text(hostname + "\n")
    (root / "etc/timezone").write_text("Pacific/Auckland\n")
    if not (root / "etc/fstab").exists():
        (root / "etc/fstab").write_text("UUID=ROOT1 / xfs defaults 0 0\n")

    def set_hostname(cmd, _input):
        (root / "etc/hostname").write_text(cmd[-1] + "\n")
        return 0, "", ""

    def set_timezone(cmd, _input):
        (root / "etc/timezone").write_text(cmd[-1] + "\n")
        return 0, "", ""

    ctx.runner.on("hostnamectl", "set-hostname", reply=set_hostname)
    ctx.runner.on("timedatectl", "set-timezone", reply=set_timezone)
    ctx.runner.on("timedatectl", "show", reply=lambda cmd, _in: (0, (root / "etc/timezone").read_text(), ""))
    return ctx


def driver_packages(root: Path, edition: str, kind: str) -> dict:
    """{package: version} for every package S7's driver plan lists on this machine."""
    probe = root / "probe"
    probe.mkdir(parents=True, exist_ok=True)
    base = "el" if edition.startswith("dod") else "fedora"
    ctx = _finish(adf.machine(probe, kind, base, edition, runner=server_runner()), probe, "probe")
    status = Engine(ctx).status()
    comps = ((status.get("modules") or {}).get("ai-drivers") or {}).get("plan", {}).get("components") or []
    return {p: "7.1.0-1" for c in comps for p in (c.get("packages") or [])}


def machine(tmp: Path, edition: str, kind: str | None = None, *, drivers_ready: bool = False,
            hostname: str | None = None, mounted: bool = False):
    kind = kind or KINDS[edition]
    base = "el" if edition.startswith("dod") else "fedora"
    installed = driver_packages(tmp / ".pk", edition, kind) if drivers_ready else None
    root = tmp / "root"
    root.mkdir(parents=True, exist_ok=True)
    runner = server_runner(mounted=mounted)
    if base == "el":                                    # what the DOD installer leaves: FIPS mode, SELinux enforcing
        for rel, text in {"proc/sys/crypto/fips_enabled": "1\n", "etc/crypto-policies/state/current": "FIPS\n",
                          "etc/crypto-policies/config": "FIPS\n"}.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        runner.on("getenforce", stdout="Enforcing\n")
        runner.on("update-crypto-policies", "--show", stdout="FIPS\n")
    extra = None
    if drivers_ready and kind in ("strix", "gorgon"):     # "AI first" unified memory applied: all but 10 % for the GPU
        total = {"strix": 125.0, "gorgon": 187.5}[kind]
        gtt = round(total - max(8.0, total * 0.1), 1)
        extra = {"sys/class/drm/card1/device/mem_info_gtt_total": str(int(gtt * 1024 ** 3)),
                 "sys/module/ttm/parameters/pages_limit": str(int(gtt * 262144))}
    ctx = adf.machine(root, kind, base, edition, runner=runner, installed=installed, extra=extra)
    return _finish(ctx, root, hostname or HOSTNAMES[edition])
