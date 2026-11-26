"""Platform adapters: the few places where the engine works differently on one base (S6; blueprint 3.1 bases
fedora | el | ubuntu-layer). The engine asks here; on fedora and el every answer is "as before".

  firewall_for(ctx)     the ctx.firewall to use (ubuntu-layer: ufw; else None = firewalld, quorate.context.Firewall)
  gateway_listen(ctx)   extra render_nginx() arguments: which ports the gateway serves and, when the layer moved an
                        existing CIPHER behind it, the upstream for names the gateway does not know ({} elsewhere)
  heal_policy(ctx)      what Quorate Heal must leave alone on this machine

On the layer these come from /etc/quorate/layer.json, written by `quorate-layer install` (src/layer/). That file is
0644 and holds no secrets.
"""

from __future__ import annotations

import re
from typing import Any

LAYER_JSON = "/etc/quorate/layer.json"
LOOPBACK_UPSTREAM = re.compile(r"^https?://127\.0\.0\.1:(\d{1,5})$")


def layer_state(ctx: Any) -> dict:
    if getattr(ctx, "base", None) != "ubuntu-layer":
        return {}
    data = ctx.read_json(LAYER_JSON, {})
    return data if isinstance(data, dict) else {}


def firewall_for(ctx: Any) -> Any:
    if ctx.platform.base == "ubuntu-layer":
        from quorate.ufw import UfwFirewall
        return UfwFirewall(ctx)
    return None


def _port(value: Any, default: int | None) -> int | None:
    if value is None:
        return None
    try:
        port = int(value)
    except (TypeError, ValueError):
        return default
    return port if 0 < port < 65536 else default


def gateway_listen(ctx: Any) -> dict:
    """{} (ports 80 and 443, as everywhere), or on the layer e.g.
    {"http_port": None, "https_port": 443}                  port 80 belongs to something else (CIPHER): not used
    {"http_port": 80, "https_port": 443, "default_upstream": "http://127.0.0.1:8190"}   CIPHER moved behind it"""
    gw = layer_state(ctx).get("gateway")
    if not isinstance(gw, dict):
        return {}
    out: dict = {"http_port": _port(gw.get("http_port", 80), 80), "https_port": _port(gw.get("https_port"), 443) or 443}
    upstream = gw.get("default_upstream")
    if isinstance(upstream, str) and LOOPBACK_UPSTREAM.match(upstream):
        out["default_upstream"] = upstream
    return out


class HealPolicy:
    """What Quorate Heal leaves alone. Default: nothing (heal acts on every Compose stack and may restart
    NetworkManager after 10 minutes without a gateway)."""

    def __init__(self, leave_projects: tuple[str, ...] = (), leave_dirs: tuple[str, ...] = (),
                 restart_network: bool = True) -> None:
        self.leave_projects = set(leave_projects)
        self.leave_dirs = tuple(d.rstrip("/") for d in leave_dirs if d)
        self.restart_network = restart_network

    def leave_alone(self, row: dict) -> bool:
        """A `docker ps --format '{{json .}}'` row of a container Heal must not touch."""
        labels = {}
        for part in (row.get("Labels") or "").split(","):
            key, _, value = part.partition("=")
            labels[key.strip()] = value.strip()
        project = labels.get("com.docker.compose.project", "")
        workdir = labels.get("com.docker.compose.project.working_dir", "").rstrip("/")
        if project and project in self.leave_projects:
            return True
        return bool(workdir) and any(workdir == d or workdir.startswith(d + "/") for d in self.leave_dirs)


def heal_policy(ctx: Any) -> HealPolicy:
    """On the layer: CIPHER keeps its own self-repair (its cron heal), so Quorate Heal leaves its containers alone,
    and it never restarts NetworkManager on a shared DGX machine (cluster links, other users)."""
    state = layer_state(ctx)
    if not state:
        return HealPolicy()
    cipher = state.get("cipher") if isinstance(state.get("cipher"), dict) else {}
    dirs = tuple(d for d in [cipher.get("dir")] if isinstance(d, str))
    projects = tuple(p for p in [cipher.get("project")] if isinstance(p, str) and p)
    return HealPolicy(leave_projects=projects, leave_dirs=dirs, restart_network=False)
