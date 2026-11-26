"""The consumer app stacks (S5): media (Plex, Jellyfin, Seerr, Tdarr), library automation and downloads (the *arr
apps, qBittorrent, SABnzbd), games (RomM, Crafty) and game servers. Each app is behind the gateway at
https://<app>.<domain> (its LAN port stays, as in Quorate 1), signs in through Quorate's identity provider where the
app can (stack.json "oidc"), and transcodes on the GPU this machine has (AMD/Intel VA-API, NVIDIA NVENC).

The stacks moved here from the stacks module (their stack.json says "module": "apps"). Choices for them that still
come under "stacks" (a Quorate 1 setup.json, Quorate 1's page) are taken over at the next Apply; see
docs/decisions/apps.md.
"""

from __future__ import annotations

from quorate import paths
from quorate import schema as sch
from quorate.module import Module, SetupError
from quorate.net import lan
from quorate.platform import CONSUMER
from quorate.schema import field, info, option
from quorate.stacks import homepage_config

ENCODING_XML = "/srv/appdata/jellyfin/encoding.xml"     # Jellyfin's transcoding settings (linuxserver: /config)
TRANSCODE = {
    "vaapi": ("VA-API on the built-in graphics (AMD Radeon, Intel)", "vaapi"),
    "nvenc": ("NVIDIA NVENC on the NVIDIA GPU", "nvenc"),
}


def transcoder(hardware: dict) -> str | None:
    """Which hardware transcoding this machine can do: nvenc (NVIDIA driver loaded), vaapi (a /dev/dri GPU: the
    Radeon 8060S/8065S of the Halo machines, Intel graphics), or None."""
    hw = hardware or {}
    if hw.get("nvidia_driver"):
        return "nvenc"
    if hw.get("dri") or hw.get("profile") in ("amd-halo", "amd"):
        return "vaapi"
    return None


def encoding_xml(kind: str) -> str:
    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             '<EncodingOptions xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
             'xmlns:xsd="http://www.w3.org/2001/XMLSchema">',
             "  <!-- Made by Quorate Setup before Jellyfin's first start; Jellyfin owns this file from now on. -->",
             f"  <HardwareAccelerationType>{TRANSCODE[kind][1]}</HardwareAccelerationType>",
             "  <EnableHardwareEncoding>true</EnableHardwareEncoding>",
             "  <TranscodingTempPath>/transcode</TranscodingTempPath>"]
    if kind == "vaapi":
        lines.append("  <VaapiDevice>/dev/dri/renderD128</VaapiDevice>")
    lines.append("</EncodingOptions>")
    return "\n".join(lines) + "\n"


CRAFTY_ALL = "25500-25600"          # Quorate 1's range for Crafty's Minecraft servers
CRAFTY_SHARED = "25566-25600"       # ... while Game servers' Minecraft server holds 25565


class Apps(Module):
    id = "apps"
    title = "Media and games"
    summary = "Plex and Jellyfin, library automation, a ROM library and game servers, each at its own address."
    group = "Apps"
    order = 70
    editions = CONSUMER
    requires = ("stacks",)

    def mine(self, ctx) -> dict:
        return {i: s for i, s in ctx.stacks.all().items() if s.module == self.id}

    # -------------------------------------------------------------------------------------------- the form
    def stacks_config(self, ctx) -> dict:
        data = ctx.store.data.get("modules") if isinstance(ctx.store.data, dict) else None
        cfg = (data or {}).get("stacks")
        return cfg if isinstance(cfg, dict) else {}

    def schema(self, ctx):
        old = self.stacks_config(ctx)
        fields = []
        for stack in self.mine(ctx).values():
            default = old.get(stack.id, stack.default_for(ctx.edition))
            fields.append(field(stack.id, "toggle", stack.title, help=stack.about, default=bool(default), stack=True))
            for s in stack.settings:
                extra = {k: v for k, v in s.items() if k not in ("key", "env", "true_value", "false_value",
                                                                 "make_dirs", "path_prefixes", "generate")}
                key = f"{stack.id}.{s['key']}"
                if key in old and s.get("type") != "password" and s.get("save") is not False:
                    extra["default"] = old[key]
                extra["key"] = key
                extra["when"] = {"key": stack.id, "truthy": True}
                fields.append(extra)
        if not fields:
            fields.append(info("No media or game apps are offered on this machine."))
        kind = transcoder(ctx.hardware)
        fields.append(field("transcoding", "select", "Video transcoding", default="auto", options=[
            option("auto", "Use the graphics" if kind else "Automatic",
                   help=(f"{TRANSCODE[kind][0]}: Jellyfin, Plex and Tdarr get the GPU." if kind else
                         "No GPU for video was found: transcoding uses the processor.")),
            option("off", "Processor only", help="The apps never get the GPU.")],
            **({"when": {"key": "media", "truthy": True}} if "media" in self.mine(ctx) else {})))
        return {"summary": self.summary, "group": "Apps", "icon": "film", "fields": fields}

    # -------------------------------------------------------------------------------------------- apply
    def legacy(self, ctx) -> dict:
        """Choices for these stacks that came under "stacks" (Quorate 1's page and setup.json; tests of the core):
        taken out of the stacks module's choices (so nothing of them, no password, is saved there) and returned
        when they are new in this request, or settings."""
        cfg = self.stacks_config(ctx)
        if not cfg:
            return {}
        disk = ctx.read_json(paths.SETUP_JSON, {})
        before = ((disk.get("modules") or {}).get("stacks") or {}) if isinstance(disk, dict) else {}
        mine = self.mine(ctx)
        out = {}
        for key in list(cfg):
            stack_id = key.split(".", 1)[0]
            if stack_id not in mine:
                continue
            value = cfg.pop(key)
            if "." in key or key not in before or before.get(key) != value:
                out[key] = value
        return out

    def apply(self, ctx, choices):
        mine = self.mine(ctx)
        taken = self.legacy(ctx)
        if taken:
            form = self.schema(ctx)
            choices = sch.validate(form, {**choices, **taken})
            ctx.config.clear()
            ctx.config.update(sch.sanitize(form, choices))
        chosen = [i for i, s in mine.items() if s.required or choices.get(i)]
        for stack_id in mine:                     # the core's view of "stacks" (Quorate 1 status) stays right
            self.stacks_config(ctx)[stack_id] = stack_id in chosen
        ctx.systemctl("enable", "--now", "docker")
        uid, gid = ctx.stacks.owner()
        kind = transcoder(ctx.hardware) if choices.get("transcoding", "auto") == "auto" else None
        failed = []
        for stack_id in chosen:
            settings = {k.split(".", 1)[1]: v for k, v in choices.items() if k.startswith(stack_id + ".")}
            env = None
            if stack_id == "games":
                # Crafty's server ports and the Minecraft server (Game servers) would both publish 25565
                env = {"CRAFTY_PORTS": CRAFTY_SHARED if "game-servers" in chosen else CRAFTY_ALL}
                if "game-servers" in chosen:
                    ctx.detail(f"Crafty's Minecraft servers use ports {CRAFTY_SHARED}: 25565 is the Minecraft "
                               "server's (Game servers)")
            ctx.stacks.install(stack_id, settings=settings, env=env)
            if stack_id == "media":
                self.transcoding(ctx, kind, uid, gid)
            rc = ctx.stacks.up(stack_id)
            if rc != 0:
                failed.append(stack_id)
                ctx.warn(f"{stack_id} did not start (exit {rc}); its log is in Dozzle")
        for stack_id in mine:
            if stack_id not in chosen and ctx.stacks.is_installed(stack_id):
                ctx.say(f"Stopping {stack_id} (not chosen; its files stay in {ctx.stacks.target(stack_id)})")
                ctx.stacks.down(stack_id)
        for stack_id in mine:
            ctx.config[stack_id] = stack_id in chosen
        self.homepage(ctx, [mine[i] for i in chosen], [mine[i] for i in mine if ctx.previous.get(i)])
        if failed:
            raise SetupError(f"Set up, but these stacks did not start: {', '.join(failed)}")
        for stack_id in chosen:
            for svc in mine[stack_id].services:
                if svc.get("route"):
                    ctx.detail(f"{svc['name']}: https://{ctx.fqdn(svc['route'])}")

    def transcoding(self, ctx, kind: str | None, uid: int, gid: int) -> None:
        """Jellyfin's transcoding settings before its first start (only while it has none: then Jellyfin's own
        dashboard decides). The /dev/dri and NVIDIA lines of the compose file are switched on by the stacks
        engine when the device or the driver is there."""
        if kind is None or ctx.exists(ENCODING_XML):
            return
        ctx.mkdir("/srv/appdata/jellyfin", owner=(uid, gid))
        ctx.write_file(ENCODING_XML, encoding_xml(kind), 0o644, backup=False, owner=(uid, gid))
        ctx.detail(f"Jellyfin transcodes with {TRANSCODE[kind][0]}")

    def homepage(self, ctx, chosen: list, before: list) -> None:
        """The Homepage dashboard lists these apps too: its services.yaml (written by the stacks module when it was
        missing) is made again with them while nobody has changed it."""
        path = f"{paths.APPDATA}/homepage/services.yaml"
        current = ctx.read_file(path)
        if current is None:
            return
        cfg = ctx.module_config("stacks")
        base = [s for i, s in ctx.stacks.all().items() if s.module == "stacks" and (s.required or cfg.get(i))]
        host = lan(ctx)["address"] or ctx.hostname()
        # same link rule as the stacks module's Homepage files (U4): gateway names while the gateway is on
        domain = ctx.domain if ctx.store.state("gateway").get("enabled", True) else None

        def text(extra: list) -> str:
            ordered = sorted(base + extra, key=lambda s: (s.order, s.id))
            return homepage_config(ordered, host, domain=domain)["services.yaml"]
        want = text(chosen)
        if current != want and current in (text([]), text(before)):
            uid, gid = ctx.stacks.owner()
            ctx.write_file(path, want, 0o644, backup=False, owner=(uid, gid))

    # -------------------------------------------------------------------------------------------- status
    def status(self, ctx):
        mine = self.mine(ctx)
        states = ctx.stacks.states()
        cfg = ctx.config if ctx.module_id else {}
        host = lan(ctx)["address"] or ctx.hostname()
        stacks = []
        for stack_id, stack in mine.items():
            st = states.get(stack_id, {})
            on = bool(cfg.get(stack_id))
            if not on:
                state = "off"
            elif not st.get("containers"):
                state = "starting" if st.get("made") else "not installed"
            elif st.get("unhealthy"):
                state = "unhealthy"
            elif st.get("running", 0) >= st.get("containers", 0):
                state = "running"
            else:
                state = "stopped" if not st.get("running") else "partly running"
            services = []
            for svc in stack.services:
                base = f"https://{ctx.fqdn(svc['route'])}" if svc.get("route") else None
                url = base + svc.get("path", "") if base else None
                entry = {"name": svc["name"], "about": svc.get("about", ""), "icon": svc.get("icon"),
                         "route": svc.get("route"), "url": url, "state": state,
                         "lan_url": (f"{svc.get('scheme', 'http')}://{host}:{svc['port']}{svc.get('path', '')}"
                                     if svc.get("port") else None),
                         "settings_url": (base + svc["settings_path"]) if base and svc.get("settings_path") else None,
                         "sso": bool(svc.get("oidc"))}
                services.append(entry)
            stacks.append({"id": stack_id, "title": stack.title, "about": stack.about, "group": stack.group,
                           "enabled": on, "installed": bool(st.get("made")), "state": state,
                           "running": st.get("running", 0), "containers": st.get("containers", 0),
                           "gpu": stack.gpu, "services": services})
        kind = transcoder(ctx.hardware)
        return {"stacks": stacks, "transcoding": {"choice": cfg.get("transcoding", "auto"), "hardware": kind,
                                                  "label": TRANSCODE[kind][0] if kind else "the processor"}}

    def health(self, ctx):
        states = ctx.stacks.states()
        chosen = [i for i in self.mine(ctx) if ctx.config.get(i)]
        down = [i for i in chosen if states.get(i, {}).get("containers") and
                states[i].get("running", 0) < states[i]["containers"]]
        return {"ok": not down, "detail": f"not running: {', '.join(down)}" if down else "", "services": [],
                "public": {"stacks": {i: {"running": states.get(i, {}).get("running", 0),
                                          "containers": states.get(i, {}).get("containers", 0)} for i in chosen}}}

    def actions(self):
        return {"status": lambda ctx, payload: {"values": {"apps": self.status(ctx)}}, "restart": self.restart}

    def restart(self, ctx, payload):
        stack_id = str(payload.get("stack") or "")
        if stack_id not in self.mine(ctx) or not ctx.stacks.is_installed(stack_id):
            raise SetupError(f"There is no installed app stack called {stack_id!r}.")
        proc = ctx.run(ctx.stacks.compose_cmd(stack_id, "restart"), check=False, timeout=300)
        if proc.returncode != 0:
            raise SetupError(f"{stack_id} did not restart: " + ((proc.stderr or proc.stdout or "").strip()
                                                               .splitlines() or ["no answer"])[-1])
        return {"message": f"{self.mine(ctx)[stack_id].title} restarted."}
