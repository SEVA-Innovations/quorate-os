"""Quorate 1 compatibility, until U1's Control Center replaces the Quorate 1 page (src/cockpit/quorate/).

* migrate_config(): a Quorate 1 /etc/quorate/setup.json (flat keys) as module choices.
* from_quorate1(): a Quorate 1 apply request (flat keys) as {"user", "modules": {...}}.
* status_view(): the Quorate 1 status keys the old page reads, made from the module statuses.
"""

from __future__ import annotations

from typing import Any

LEGACY_KEYS = {"hostname", "timezone", "apps_disk", "media", "stacks", "share", "tailscale", "quiet_fans",
               "rom_library", "minecraft_eula", "plex_claim", "valheim_password", "palworld_password"}
STACK_SETTINGS = {"plex_claim": "media.plex_claim", "rom_library": "games.rom_library",
                  "minecraft_eula": "game-servers.minecraft_eula", "valheim_password": "game-servers.valheim_password",
                  "palworld_password": "game-servers.palworld_password"}
KNOWN_STACKS = ("core", "media", "arr", "monitoring", "games", "network", "game-servers")


def is_quorate1(request: dict) -> bool:
    return isinstance(request, dict) and "modules" not in request and bool(LEGACY_KEYS & set(request))


def from_quorate1(choices: dict) -> dict:
    """The Quorate 1 page's choices as a Quorate 2 request."""
    modules: dict[str, dict] = {}
    from quorate.util import safe_name
    system = {k: choices[k] for k in ("hostname", "timezone") if choices.get(k)}
    if system.get("hostname"):
        system["hostname"] = safe_name(system["hostname"], underscore=False, limit=63)
    if system:
        modules["system"] = system
    if "apps_disk" in choices or "media" in choices:
        modules["storage"] = {"apps_disk": choices.get("apps_disk") or "",
                              "media": [{"uuid": m.get("uuid"), "name": m.get("name") or ""}
                                        for m in choices.get("media") or [] if isinstance(m, dict)]}
    if "stacks" in choices:
        chosen = set(choices.get("stacks") or [])
        stacks: dict[str, Any] = {name: name in chosen for name in KNOWN_STACKS}
        for old, new in STACK_SETTINGS.items():
            if old in choices:
                stacks[new] = choices[old]
        modules["stacks"] = stacks
    share = choices.get("share")
    if isinstance(share, dict):
        modules["share"] = {"enabled": bool(share.get("enabled")), "password": share.get("password") or ""}
    ts = choices.get("tailscale")
    if isinstance(ts, dict):
        modules["remote-access"] = {"enabled": bool(ts.get("enabled")), "routes": bool(ts.get("routes")),
                                    "exit_node": bool(ts.get("exit_node")), "ssh": bool(ts.get("ssh"))}
    if "quiet_fans" in choices:
        modules["fans"] = {"enabled": bool(choices.get("quiet_fans"))}
    return {"user": choices.get("user") or "", "modules": modules}


def migrate_config(old: dict) -> dict:
    """A Quorate 1 setup.json as a Quorate 2 one (no secrets were ever saved in it)."""
    request = from_quorate1(old)
    modules = {}
    state = {}
    applied = old.get("applied_at")
    for module_id, choices in request["modules"].items():
        enabled = choices.pop("enabled", True)
        modules[module_id] = {k: v for k, v in choices.items() if "password" not in k and "claim" not in k}
        state[module_id] = {"enabled": bool(enabled), "applied_at": applied, "ok": True}
    return {"modules": modules, "state": state, "applied_at": applied, "user": old.get("user"),
            "migrated_from": "quorate-1"}


def status_view(status: dict) -> dict:
    """The keys the Quorate 1 page reads (version, hostname, lan, timezone, disks, gpus, tailscale, docker, stacks,
    stack_states, fans, secure_boot, config, heal_log)."""
    mods = status.get("modules", {})
    system, storage, stacks = mods.get("system", {}), mods.get("storage", {}), mods.get("stacks", {})
    gpu, remote, fans = mods.get("gpu", {}), mods.get("remote-access", {}), mods.get("fans", {})
    config_modules = status.get("_config", {})
    cfg: dict[str, Any] = {}
    sys_cfg = config_modules.get("system", {})
    cfg.update({k: sys_cfg[k] for k in ("hostname", "timezone") if k in sys_cfg})
    st_cfg = config_modules.get("storage", {})
    if st_cfg:
        cfg["apps_disk"] = st_cfg.get("apps_disk") or ""
        cfg["media"] = st_cfg.get("media") or []
    stk_cfg = config_modules.get("stacks", {})
    if stk_cfg:
        cfg["stacks"] = [s for s in KNOWN_STACKS if stk_cfg.get(s)]
        for old, new in STACK_SETTINGS.items():
            if new in stk_cfg and "password" not in old and "claim" not in old:
                cfg[old] = stk_cfg[new]
    state = status.get("state", {})
    cfg["share"] = {"enabled": bool(state.get("share", {}).get("enabled"))}
    ra = config_modules.get("remote-access", {})
    cfg["tailscale"] = {"enabled": bool(state.get("remote-access", {}).get("enabled")),
                        "routes": bool(ra.get("routes", True)), "exit_node": bool(ra.get("exit_node")),
                        "ssh": bool(ra.get("ssh"))}
    cfg["quiet_fans"] = bool(state.get("fans", {}).get("enabled"))
    return {
        "hostname": system.get("hostname") or status.get("hostname"),
        "lan": system.get("lan") or {"interface": None, "address": None, "network": None, "gateway": None},
        "timezone": system.get("timezone", ""),
        "disks": storage.get("disks", []),
        "gpus": gpu.get("gpus") or {"nvidia": False, "nvidia_driver": False, "dri": False, "names": []},
        "secure_boot": bool(gpu.get("secure_boot")),
        "tailscale": remote.get("tailscale") or {"installed": False, "state": "Unknown", "auth_url": "", "ips": [],
                                                 "name": ""},
        "docker": bool(stacks.get("docker")),
        "stacks": stacks.get("stacks", {}),
        "stack_states": stacks.get("stack_states", {}),
        "fans": fans.get("channels", []),
        "config": cfg,
        "heal_log": system.get("heal_log", []),
    }


def stacks_table() -> dict:
    """The Quorate 1 STACKS table (title, about, group, required, services as (name, port, scheme, path, about))
    from the stack.json files, for the Quorate 1 page's test (tests/page_test.js)."""
    from quorate import paths
    from quorate.stacks import discover
    out = {}
    for stack_id, stack in discover(paths.stack_sources()).items():
        out[stack_id] = {"title": stack.title, "about": stack.about, "group": stack.group, "required": stack.required,
                         "services": [(s["name"], s.get("port"), s.get("scheme", "http"), s.get("path", ""),
                                       s.get("about", "")) for s in stack.services if s.get("port")]}
    return out
