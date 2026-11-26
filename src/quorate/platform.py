"""Which Quorate this is (blueprint 3.1): edition, base, arch. Reads files only; no network, no root.

  edition   /etc/quorate/edition (one line), else VARIANT_ID in /etc/os-release, else consumer-server
  base      fedora | el | ubuntu-layer, from os-release ID / ID_LIKE
  arch      x86_64 | aarch64 (platform.machine(), normalised)
"""

from __future__ import annotations

import platform as _pyplatform
from pathlib import Path
from typing import Any, Callable

EDITIONS: dict[str, dict] = {
    "consumer-server": {"name": "Quorate Server", "dod": False, "desktop": False},
    "consumer-desktop": {"name": "Quorate Desktop", "dod": False, "desktop": True},
    "dod-server": {"name": "Quorate DOD Server", "dod": True, "desktop": False},
    "dod-desktop": {"name": "Quorate DOD Desktop", "dod": True, "desktop": True},
}
ALL_EDITIONS = frozenset(EDITIONS)
CONSUMER = frozenset(e for e, v in EDITIONS.items() if not v["dod"])
DOD = frozenset(e for e, v in EDITIONS.items() if v["dod"])
DEFAULT_EDITION = "consumer-server"
BASES = ("fedora", "el", "ubuntu-layer")
EL_IDS = {"rhel", "rocky", "almalinux", "centos", "ol", "eurolinux", "circle"}


def read_os_release(text: str) -> dict[str, str]:
    """KEY=value lines (values may be quoted) into a dict."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def edition_from(edition_file: str | None, os_release: dict[str, str]) -> str:
    for candidate in ((edition_file or "").strip().splitlines()[:1] + [os_release.get("VARIANT_ID", "")]):
        candidate = candidate.strip().lower()
        if candidate in EDITIONS:
            return candidate
    return DEFAULT_EDITION


def base_from(os_release: dict[str, str]) -> str:
    os_id = os_release.get("ID", "").lower()
    like = set(os_release.get("ID_LIKE", "").lower().split())
    if os_id == "ubuntu" or "ubuntu" in like or os_id == "debian":
        return "ubuntu-layer"
    if os_id in EL_IDS or like & {"rhel", "centos"}:
        return "el"
    return "fedora"


def normalize_arch(machine: str) -> str:
    machine = (machine or "").lower()
    return {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64", "armv8": "aarch64"}.get(machine, machine)


class Platform:
    """What a module sees as ctx.platform (and as ctx.edition, ctx.base, ctx.arch, ctx.hardware)."""

    def __init__(self, edition: str = DEFAULT_EDITION, base: str = "fedora", arch: str = "x86_64",
                 os_release: dict[str, str] | None = None,
                 hardware: dict | Callable[[], dict] | None = None) -> None:
        if edition not in EDITIONS:
            raise ValueError(f"unknown edition {edition!r}")
        self.edition = edition
        self.base = base
        self.arch = arch
        self.os_release = dict(os_release or {})
        self._hardware = hardware

    @property
    def is_dod(self) -> bool:
        return bool(EDITIONS[self.edition]["dod"])

    @property
    def is_desktop(self) -> bool:
        return bool(EDITIONS[self.edition]["desktop"])

    @property
    def edition_name(self) -> str:
        return str(EDITIONS[self.edition]["name"])

    @property
    def os_name(self) -> str:
        return self.os_release.get("PRETTY_NAME") or self.os_release.get("NAME") or "Linux"

    @property
    def hardware(self) -> dict:
        """The hardware profile (quorate.hardware), worked out on first use."""
        if callable(self._hardware):
            self._hardware = self._hardware()
        if self._hardware is None:
            from quorate import hardware
            self._hardware = hardware.detect()
        return self._hardware

    def as_dict(self, with_hardware: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {"edition": self.edition, "edition_name": self.edition_name, "base": self.base,
                               "arch": self.arch, "is_dod": self.is_dod, "is_desktop": self.is_desktop,
                               "os": self.os_name}
        if with_hardware:
            out["hardware"] = self.hardware
        return out


def _read(path: Path) -> str | None:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def detect(root: str | Path = "/", runner: Any = None, machine: str | None = None) -> Platform:
    """The platform of the system under `root` (tests pass a folder with etc/os-release and etc/quorate/edition)."""
    root = Path(root)
    os_release = read_os_release(_read(root / "etc/os-release") or _read(root / "usr/lib/os-release") or "")
    edition = edition_from(_read(root / "etc/quorate/edition"), os_release)

    def hardware() -> dict:
        from quorate import hardware as hw
        return hw.detect(root, runner)

    return Platform(edition=edition, base=base_from(os_release),
                    arch=normalize_arch(machine or _pyplatform.machine()), os_release=os_release, hardware=hardware)
