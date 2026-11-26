"""The Quorate layer for DGX OS 7 (Ubuntu 24.04, arm64): Quorate's Control Center, setup engine and gateway on top
of the system NVIDIA ships on the GB10 machines, without wiping anything (blueprint 1.2, path (a)).

  quorate-layer install --edition consumer-server|dod-server [--yes] [--dry-run] [--keep-cipher-port | --adopt-cipher]
  quorate-layer status [--json]
  quorate-layer uninstall [--yes] [--dry-run] [--remove-packages] [--purge]

Standard library only (Python >= 3.9; DGX OS 7 has 3.12). The setup engine (the `quorate` package) is next to it in
/usr/lib/quorate/python, or src/ in the repository.
"""

from __future__ import annotations

from pathlib import Path


def _version() -> str:
    for candidate in (Path(__file__).resolve().parents[3] / "VERSION", Path("/usr/share/quorate/VERSION")):
        try:
            text = candidate.read_text().strip()
        except OSError:
            continue
        if text:
            return text
    return "2.0.0"


__version__ = _version()
