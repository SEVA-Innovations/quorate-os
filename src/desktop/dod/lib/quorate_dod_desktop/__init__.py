"""Quorate DOD Desktop helpers: classification marking, system-use notices, smart card sign-in, session sync.

Installed to /usr/lib/quorate/python/quorate_dod_desktop/ (next to A1's `quorate` package). Standard library only,
Python >= 3.9. Every function that touches the system takes a `Context` so tests can run it against a temporary
root folder with a recording command runner (no root needed).
"""
from __future__ import annotations

__all__ = ["__version__"]
__version__ = "2.0.0"
