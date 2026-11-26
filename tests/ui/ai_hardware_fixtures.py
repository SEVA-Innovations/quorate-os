#!/usr/bin/python3
"""Make tests/ui/fixtures/ai-hardware-{consumer,dod}.json from the real ai-drivers / ai-devices modules in a dry run
(S7): a Ryzen AI Max+ 395 on Fedora 45 (a USB driver pack plugged in, two AI devices) and on AlmaLinux 10.3 (DOD,
one EL worker in FIPS mode). The page tests and screenshots use these, so they show what the modules really say.

  python3 tests/ui/ai_hardware_fixtures.py [--check]
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]

from ai_driver_fixtures import machine, make_pack  # noqa: E402
from quorate.modules import ai_devices as dev  # noqa: E402
from quorate.modules import ai_drivers as ad  # noqa: E402

NOW = 1795700000        # fixed, so the files do not change on every run (the page shows "x min ago" from it)


def worker(wid, name, os_, addr, hw, runtime, models, ago, fips=False):
    return dev.public_worker({
        "id": wid, "name": name, "server_name": f"{wid}.workers.quorate.home.arpa", "address": addr, "port": 8443,
        "os": os_, "hardware": hw, "runtime": runtime, "models": models, "fips": fips, "joined_at": NOW - 86400 * 3,
        "last_seen": NOW - ago, "state": "ready" if models else "starting",
        "cert": {"not_after": "Dec 28 10:00:00 2027 GMT"}}, now=NOW)


def build(kind: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if kind == "consumer":
            ctx = machine(tmp, "strix", "fedora", "consumer-server",
                          installed={"amd-gpu-firmware": "20261019-1.fc45", "mesa-vulkan-drivers": "26.0.2-1.fc45",
                                     "vulkan-loader": "1.4.321-1.fc45", "vulkan-tools": "1.4.321-1.fc45"},
                          extra={"usr/share/vulkan/icd.d/radeon_icd.x86_64.json": "{}"})
            make_pack(tmp / "run/media/jim/QDRIVERS/quorate-driver-pack", "fedora", "x86_64", ["xrt", "rocm"])
        else:
            ctx = machine(tmp, "strix", "el", "dod-server", secure_boot=True)
            (tmp / "proc/sys/crypto").mkdir(parents=True)
            (tmp / "proc/sys/crypto/fips_enabled").write_text("1\n")
        ctx.user = "jim"
        status = ad.AiDrivers().status(ctx)
    status["facts"]["scanned_at"] = "2026-11-26 09:30:00"
    for p in status["facts"]["packs"]:
        p["created"] = "2026-11-25T22:00:00Z"
    if kind == "consumer":
        workers = [
            worker("wk3m9tq2hxa", "Halo two", {"family": "linux", "distro": "fedora", "name": "Fedora Linux 45"},
                   "192.168.1.42", {"profile": "amd-halo", "cpu": "AMD RYZEN AI MAX+ 395", "memory_gb": 125},
                   {"kind": "lemonade", "port": 13305}, ["qwen3-32b-GGUF", "gpt-oss-120b-GGUF", "whisper-large-v3"], 25),
            worker("wp7rv4c8nde", "Gaming PC", {"family": "windows", "distro": "windows", "name": "Windows 11 Pro"},
                   "192.168.1.57", {"profile": "nvidia", "cpu": "Intel Core i7-12700K", "memory_gb": 64},
                   {"kind": "lemonade", "port": 13305}, ["llama-3.1-8b-GGUF"], 3600 * 5),
        ]
        pending = [{"id": "H7KQ2M", "name": "DGX Spark", "os": "linux", "expires": NOW + 2400}]
        settings = {"token_minutes": 60, "worker_port": 8443, "allow_online": True, "allow_windows": True,
                    "allow_non_fips": False, "lan_networks": []}
    else:
        workers = [worker("wc2n8xk4rmb", "Field node 2", {"family": "linux", "distro": "el", "name": "AlmaLinux 10.3"},
                          "10.20.0.31", {"profile": "nvidia", "cpu": "AMD EPYC 9124", "memory_gb": 256},
                          {"kind": "vllm", "port": 8000}, ["Llama-3.3-70B-Instruct-FP8"], 40, fips=True)]
        pending = []
        settings = {"token_minutes": 30, "worker_port": 8443, "allow_online": False, "allow_windows": False,
                    "allow_non_fips": False, "lan_networks": ["10.20.0.0/24"]}
    devices = {"join_url": "https://ai-join.quorate.home.arpa" if kind == "consumer" else "https://ai-join.quorate.internal",
               "service": True, "ca_sha256": "5f0c" + "9a" * 30, "settings": settings, "workers": workers,
               "pending": pending}
    return {"now": NOW, "modules": {"ai-drivers": status, "ai-devices": devices},
            "state": {"ai-devices": {"title": "AI devices", "enabled": True, "optional": True},
                      "ai-drivers": {"title": "AI drivers", "enabled": True, "optional": False}}}


def main(argv: list[str]) -> int:
    check = "--check" in argv
    bad = 0
    for kind in ("consumer", "dod"):
        path = HERE / "fixtures" / f"ai-hardware-{kind}.json"
        text = json.dumps(build(kind), indent=1, sort_keys=True) + "\n"
        if check:
            if not path.exists() or path.read_text() != text:
                print(f"{path.name} is out of date: python3 tests/ui/ai_hardware_fixtures.py")
                bad = 1
        else:
            path.write_text(text)
            print(f"wrote {path.relative_to(ROOT)}")
    return bad


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
