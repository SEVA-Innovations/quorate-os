"""Small helpers shared by the modules."""

from __future__ import annotations

import re


def safe_name(name: str, *, underscore: bool = True, limit: int = 32) -> str:
    """Lower-case letters, digits, '-' (and '_' unless underscore=False); anything else becomes '-'."""
    allowed = r"[^a-z0-9_-]+" if underscore else r"[^a-z0-9-]+"
    name = re.sub(allowed, "-", (name or "").strip().lower()).strip("-")
    return name[:limit].strip("-")
