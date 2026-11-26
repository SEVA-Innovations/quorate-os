"""The app stacks this edition offers (src/stacks/*/stack.json), chosen in the form: installed to /srv/stacks,
started, and stopped again when they are not chosen any more (their files stay). A stack whose stack.json names
another "module" is left to that module (S5's apps module, for instance)."""

from __future__ import annotations

import os
import time

from quorate import paths
from quorate.module import Module, SetupError
from quorate.net import lan, tailscale_status
from quorate.schema import field, info
from quorate.stacks import THEME_MARK, allowed_hosts, homepage_config, homepage_theme

RESOLVED_DROPIN = "/etc/systemd/resolved.conf.d/90-quorate-adguard.conf"


def setting_key(stack_id: str, key: str) -> str:
    return f"{stack_id}.{key}"


class Stacks(Module):
    id = "stacks"
    title = "Apps"
    summary = "The apps this server runs, in groups you can turn on and off."
    group = "Apps"
    order = 25
    requires = ("system", "storage")

    def mine(self, ctx) -> dict:
        return {i: s for i, s in ctx.stacks.all().items() if s.module == self.id}

    def schema(self, ctx):
        fields = []
        for stack in self.mine(ctx).values():
            fields.append(field(stack.id, "toggle", stack.title, help=stack.about,
                                default=stack.required or stack.default_for(ctx.edition), locked=stack.required,
                                stack=True))
            for s in stack.settings:
                extra = {k: v for k, v in s.items() if k not in ("key", "env", "true_value", "false_value",
                                                                 "make_dirs", "path_prefixes", "generate")}
                extra["key"] = setting_key(stack.id, s["key"])
                extra["when"] = {"key": stack.id, "truthy": True}
                fields.append(extra)
            for name, spec in ctx.stacks.known()[stack.id].profiles.items():
                # R1-013: the optional parts; on DOD the Docker-socket and file tools start off
                fields.append(field(stack.profile_key(name), "toggle", spec.get("title") or name,
                                    default=ctx.edition in (spec.get("editions") or []), help=spec.get("help", ""),
                                    when={"key": stack.id, "truthy": True}))
        if "core" in self.mine(ctx):
            # R1-011: the tools that would make their first visitor an administrator get one from Quorate
            fields += [
                {"key": "dockge_password", "type": "secret_reveal", "action": "dockge_password",
                 "label": "Dockge password (user admin)",
                 "help": f"For https://{ctx.fqdn('dockge')}. Made on this server; Dockge answers only here until "
                         "it has its administrator."},
                {"key": "portainer_password", "type": "secret_reveal", "action": "portainer_password",
                 "label": "Portainer password (user admin)",
                 "help": f"For https://{ctx.fqdn('portainer')}. Made on this server."}]
        if not fields:
            fields.append(info("No app stacks are offered in this edition."))
        return {"fields": fields}

    def actions(self):
        return {"tool_password": self.tool_password, "dockge_admin": self.dockge_admin,
                "dockge_password": lambda ctx, p: self.tool_password(ctx, {"tool": "dockge"}),
                "portainer_password": lambda ctx, p: self.tool_password(ctx, {"tool": "portainer"})}

    def tool_password(self, ctx, payload):
        """The administrator password Quorate made for Dockge or Portainer (shown in the Control Center only)."""
        from quorate import firstadmin
        tool = str((payload or {}).get("tool") or "")
        if tool == "dockge":
            return {"secret": ctx.secrets.get_or_create(firstadmin.DOCKGE_SECRET, 18, "urlsafe"),
                    "secret_label": "Dockge (user admin)",
                    "message": f"Sign in at https://{ctx.fqdn('dockge')} with the user admin."}
        if tool == "portainer":
            return {"secret": ctx.secrets.get_or_create("stacks.core.portainer_admin_password", 18, "urlsafe"),
                    "secret_label": "Portainer (user admin)",
                    "message": f"Sign in at https://{ctx.fqdn('portainer')} with the user admin."}
        return {"ok": False, "message": "Choose dockge or portainer."}

    def dockge_admin(self, ctx, payload):
        """Make Dockge's administrator now (when the setup could not, for example while Dockge was still starting)."""
        made = self.ensure_dockge_admin(ctx, wait=30)
        return {"ok": made, "message": "Dockge has its administrator (user admin); its password is in Setup > Apps."
                if made else "Dockge did not answer yet; try again in a minute."}

    def ensure_dockge_admin(self, ctx, wait: float = 60) -> bool:
        """R1-011: Dockge's administrator, made by Quorate (Dockge's own first-run call) before Dockge is reachable
        from the network; True when it has one."""
        from quorate import firstadmin
        if firstadmin.dockge_has_admin(ctx):
            return True
        password = ctx.secrets.get_or_create(firstadmin.DOCKGE_SECRET, 18, "urlsafe")
        if ctx.dry_run:
            ctx.detail("Dockge: its administrator (admin) is made on the first start")
            return bool(getattr(ctx, "dockge_ready", True))
        deadline = time.monotonic() + wait
        while True:
            try:
                answer = firstadmin.dockge_setup(firstadmin.DOCKGE_URL, firstadmin.ADMIN_USER, password)
                if answer.get("ok") or firstadmin.dockge_has_admin(ctx):
                    ctx.say("Dockge: made its administrator (user admin; the password is in Setup > Apps)")
                    return True
                ctx.warn(f"Dockge did not take the administrator: {answer.get('msg') or answer}")
                return firstadmin.dockge_has_admin(ctx)
            except (firstadmin.SocketIoError, ValueError, OSError):
                if time.monotonic() > deadline:
                    return False
                time.sleep(3)

    def status(self, ctx):
        meta = {}
        for stack_id, stack in ctx.stacks.all().items():
            services = stack.services
            meta[stack_id] = {"title": stack.title, "about": stack.about, "group": stack.group,
                              "required": stack.required, "default": stack.default_for(ctx.edition),
                              "module": stack.module,
                              "services": [s["name"] for s in services],
                              "links": [[s["name"], s.get("port"), s.get("scheme", "http"), s.get("path", "")]
                                        for s in services if s.get("port") and s.get("homepage") is not False],
                              "routes": [ctx.fqdn(s["route"]) for s in services if s.get("route")],
                              # each service as the Control Center shows it (U4: no need to read stack.json itself)
                              "items": [{"name": s["name"], "container": s.get("container"), "about": s.get("about", ""),
                                         "icon": s.get("icon"), "route": s.get("route"), "port": s.get("port"),
                                         "url": (f"https://{ctx.fqdn(s['route'])}{s.get('path', '')}"
                                                 if s.get("route") else None)} for s in services]}
        return {"docker": ctx.unit_active("docker"), "stacks": meta, "stack_states": ctx.stacks.states()}

    def apply(self, ctx, choices):
        ctx.stacks.set_profile_choices(choices)           # the parts chosen now (R1-013)
        try:
            self._apply(ctx, choices)
        finally:
            ctx.stacks.set_profile_choices(None)

    def _apply(self, ctx, choices):
        mine = self.mine(ctx)
        chosen = [i for i, s in mine.items() if s.required or choices.get(i)]
        ctx.systemctl("enable", "--now", "docker")
        uid, gid = ctx.stacks.owner()
        net = lan(ctx)
        hostname = ctx.hostname()
        host = net["address"] or hostname
        extra_env: dict[str, dict] = {}
        if "core" in chosen:
            names: list = []
            if not ctx.is_dod or ctx.module_enabled("remote-access"):
                ts = tailscale_status(ctx)
                names = list(ts["ips"]) + ([ts["name"]] if ts["name"] else [])
            hosts = allowed_hosts(host, hostname, names) + f",{ctx.fqdn('homepage')}"
            from quorate import firstadmin
            dockge_ready = firstadmin.dockge_has_admin(ctx)
            extra_env["core"] = {"HOMEPAGE_ALLOWED_HOSTS": hosts,
                                 # R1-011: on this server only until Dockge has the administrator Quorate makes
                                 "DOCKGE_BIND": ctx.stacks.base_env()["QUORATE_BIND"] if dockge_ready else "127.0.0.1"}
            self.homepage(ctx, [mine[i] for i in chosen], host, uid, gid)
        self.dns_listener(ctx, any(mine[i].dns for i in chosen))
        if not ctx.is_dod:
            ctx.firewall.allow("quorate")          # the Quorate 1 app ports (consumer editions)
        failed = []
        for stack_id in chosen:
            settings = {k.split(".", 1)[1]: v for k, v in choices.items() if k.startswith(stack_id + ".")}
            ctx.stacks.install(stack_id, settings=settings, env=extra_env.get(stack_id))
            rc = ctx.stacks.up(stack_id)
            if rc != 0:
                failed.append(stack_id)
                ctx.warn(f"{stack_id} did not start (exit {rc}); its log is in Dozzle once core runs")
            elif stack_id == "core":
                self.after_core(ctx)
        for stack_id in mine:
            if stack_id not in chosen and ctx.stacks.is_installed(stack_id):
                ctx.say(f"Stopping {stack_id} (not chosen; its files stay in {ctx.stacks.target(stack_id)})")
                ctx.stacks.down(stack_id)
        for stack_id, stack in mine.items():
            ctx.config[stack_id] = stack_id in chosen
        if failed:
            raise SetupError(f"Set up, but these stacks did not start: {', '.join(failed)}")
        if "core" in chosen:
            if ctx.is_dod:
                ctx.say(f"Apps: https://{ctx.fqdn('homepage')}")
            else:
                ctx.say(f"Homepage: http://{host}:3000")

    def after_core(self, ctx) -> None:
        """Dockge gets its administrator, then answers where the edition's other tools do (consumer: the LAN, Quorate
        1's port 5001; DOD: this server and the gateway). Without one it stays on this server and off the gateway."""
        if not any(s.get("container") == "dockge" for s in ctx.stacks.get("core").services):
            return                                         # the Docker tools are off (DOD default)
        bind = ctx.stacks.base_env()["QUORATE_BIND"]
        if self.ensure_dockge_admin(ctx):
            if ctx.stacks.update_env("core", {"DOCKGE_BIND": bind}):
                ctx.stacks.up("core")
        else:
            ctx.gateway.remove_route("dockge")
            ctx.warn("Dockge has no administrator yet, so it answers only on this server (it would make its first "
                     "visitor its administrator). Setup > Apps > Make Dockge's administrator, once it runs.")

    def homepage(self, ctx, stacks, host: str, uid: int, gid: int) -> None:
        """Homepage's files, only when missing (the person edits them freely). Links go through the gateway names
        while the gateway is on; custom.css (Quorate's look, U4) is renewed while its first line still says it is
        Quorate's, so a person who edits it keeps their version."""
        folder = f"{paths.APPDATA}/homepage"
        ctx.mkdir(folder, owner=(uid, gid))
        # the gateway is on unless the person switched it off (on the first setup it is applied after the apps)
        domain = ctx.domain if ctx.store.state("gateway").get("enabled", True) else None
        level = None
        if ctx.is_dod:
            raw = ctx.read_json(paths.CLASSIFICATION_FILE, {}) or {}
            level = raw.get("level") if isinstance(raw, dict) else None
        theme = homepage_theme(ctx.stacks.all().get("core"), dod=ctx.is_dod, level=level)
        for name, text in homepage_config(stacks, host, domain=domain, theme=theme).items():
            path = f"{folder}/{name}"
            current = ctx.read_file(path) if ctx.exists(path) else None
            if current is None or (name == "custom.css" and current.startswith(THEME_MARK) and current != text):
                ctx.write_file(path, text, 0o644, backup=False, owner=(uid, gid))

    def dns_listener(self, ctx, enabled: bool) -> None:
        """A stack answering DNS on port 53 (AdGuard Home): systemd-resolved's own listener steps aside (and back
        when no stack needs the port)."""
        resolv = ctx.path("/etc/resolv.conf")
        if enabled:
            changed = ctx.write_file(RESOLVED_DROPIN, "# Made by Quorate Setup: AdGuard Home answers DNS on port 53 "
                                                      "here.\n[Resolve]\nDNSStubListener=no\n", backup=False)
            if resolv.is_symlink() and "stub-resolv" in os.readlink(resolv):
                resolv.unlink()
                resolv.symlink_to("/run/systemd/resolve/resolv.conf")
            ctx.firewall.allow("dns")
            if changed:
                ctx.systemctl("restart", "systemd-resolved")
        elif ctx.remove(RESOLVED_DROPIN):
            if resolv.is_symlink() and os.readlink(resolv) == "/run/systemd/resolve/resolv.conf":
                resolv.unlink()
                resolv.symlink_to("/run/systemd/resolve/stub-resolv.conf")
            ctx.systemctl("restart", "systemd-resolved")

    def health(self, ctx):
        states = ctx.stacks.states()
        chosen = [i for i in self.mine(ctx) if ctx.config.get(i)]
        down = [i for i in chosen if states.get(i, {}).get("containers") and not states[i]["running"]]
        return {"ok": not down, "detail": f"not running: {', '.join(down)}" if down else "",
                "services": [], "public": {"stacks": {i: {"running": states.get(i, {}).get("running", 0),
                                                          "containers": states.get(i, {}).get("containers", 0)}
                                                      for i in chosen}}}
