"""install / status / uninstall of the Quorate layer on DGX OS 7 (Ubuntu 24.04).

What install changes (and uninstall takes back), nothing else:
  * Ubuntu packages it names: Cockpit (cockpit-ws, -system, -bridge), nginx, openssl and a few tools; Tailscale from
    Tailscale's own apt repository for the consumer edition only. Simulated first; never an upgrade of the system,
    never a removal, never DGX OS's kernel, NVIDIA, CUDA, Docker or network-card packages (apt.py).
  * /etc/quorate/edition, /etc/quorate/layer.json (this record), Quorate's folders; Cockpit's login look in
    /etc/cockpit/branding; nginx's default site switched off (it is kept in sites-available); an inotify sysctl;
    Quorate Heal's timer; ufw rules only when ufw is already on.
  * An existing CIPHER is taken over by default (Jim, 26 Nov): CIPHER's two port settings (cipher.py), with a copy
    of its .env and automatic rollback, then the gateway; --keep-cipher-port leaves it exactly as it is.
What it never changes: the kernel, the NVIDIA driver, Docker's settings (/etc/docker), DGX OS's own services, an
existing CIPHER with --keep-cipher-port, the network settings, the hostname (the Control Center may, when asked).
The files themselves (engine, Control Center, units) come with the .deb.
"""

from __future__ import annotations

import json
import shutil
import time
from typing import Any, Callable

from quorate_layer import __version__, apt, cipher
from quorate_layer.host import Host, LayerError

EDITIONS = {"consumer-server": "Quorate Server", "dod-server": "Quorate DOD Server"}
STATE = "/etc/quorate/layer.json"
EDITION_FILE = "/etc/quorate/edition"
NGINX_DEFAULT = "/etc/nginx/sites-enabled/default"
NGINX_CONF = "/etc/nginx/conf.d/quorate.conf"
BRANDING_SRC = "/usr/share/cockpit/branding"
BRANDING_DEST = "/etc/cockpit/branding"
COCKPIT_DROPIN = "/etc/systemd/system/cockpit.socket.d/60-quorate-layer.conf"
SYSCTL = "/etc/sysctl.d/60-quorate-layer.conf"
SYSCTL_TEXT = ("# Quorate layer: many app containers watch many files (media servers, the *arr apps).\n"
               "fs.inotify.max_user_watches = 1048576\nfs.inotify.max_user_instances = 1024\n")
TAILSCALE_LIST = "/etc/apt/sources.list.d/tailscale.list"
TAILSCALE_KEY = "/usr/share/keyrings/tailscale-archive-keyring.gpg"
BASE_PACKAGES = ["cockpit-ws", "cockpit-system", "cockpit-bridge", "nginx", "openssl", "curl", "iproute2",
                 "pciutils", "smartmontools", "lm-sensors"]
UNITS_NOW = ["quorate-heal.timer"]
UNITS_ENABLE = ["quorate-summary.service"]
FOLDERS = (("/etc/quorate", 0o755), ("/etc/quorate/secrets", 0o700), ("/var/lib/quorate", 0o755),
           ("/var/log/quorate", 0o755))
COCKPIT_PORT = 9090
ALT_HTTPS = 8443


# ---------------------------------------------------------------------------------------------- looking
def _docker(host: Host) -> dict:
    out: dict[str, Any] = {"installed": host.which("docker") is not None}
    if not out["installed"]:
        return out
    server = host.run(["docker", "version", "--format", "{{.Server.Version}}"], timeout=30)
    out["running"] = server.returncode == 0
    out["version"] = (server.stdout or "").strip() or None
    compose = host.run(["docker", "compose", "version", "--short"], timeout=30)
    out["compose"] = (compose.stdout or "").strip() if compose.returncode == 0 else None
    runtimes = host.run(["docker", "info", "--format", "{{json .Runtimes}}"], timeout=30).stdout or ""
    cdi = any(host.exists(p) for p in ("/etc/cdi/nvidia.yaml", "/etc/cdi/nvidia.json", "/var/run/cdi/nvidia.yaml"))
    out["nvidia"] = '"nvidia"' in runtimes or cdi
    out["toolkit"] = host.which("nvidia-ctk") is not None
    out["package"] = next((p for p in ("docker-ce", "docker.io", "moby-engine") if apt.installed(host, p)), None)
    return out


def probe(host: Host, cipher_dir: str | None = None) -> dict:
    from quorate import dgx
    facts: dict[str, Any] = {"platform": dgx.detect(host.root)}
    arch = (host.run(["dpkg", "--print-architecture"], timeout=20).stdout or "").strip()
    facts["arch"] = arch or "unknown"
    try:
        from quorate import hardware
        hw = hardware.detect(host.root, host.runner)
        facts["hardware"] = {k: hw.get(k) for k in ("profile", "machine", "memory_gb", "unified_memory",
                                                    "nvidia_driver")}
    except Exception as exc:  # noqa: BLE001 - a scan problem must not stop the layer
        facts["hardware"] = {"error": f"{type(exc).__name__}: {exc}"}
    smi = host.run(["nvidia-smi", "-L"], timeout=30) if host.which("nvidia-smi") else None
    facts["nvidia_smi"] = (smi.stdout or "").strip().splitlines()[:2] if smi is not None and smi.returncode == 0 \
        else None
    facts["docker"] = _docker(host)
    facts["ports"] = host.listening()
    facts["state"] = host.read_json(STATE, {}) or {}
    remembered = (facts["state"].get("cipher") or {}).get("dir")
    facts["cipher"] = cipher.detect(host, cipher_dir, remembered)
    facts["packages"] = {p: apt.installed_version(host, p) for p in BASE_PACKAGES + ["tailscale", "ufw"]}
    from quorate.ufw import UfwFirewall
    fw = UfwFirewall(host)
    facts["ufw"] = {"installed": fw.available(), "active": fw.active()}
    return facts


def preflight(facts: dict, edition: str, adopt: bool) -> list[str]:
    """Hard problems raise; the rest come back as warnings."""
    plat = facts["platform"]
    warnings = []
    if edition not in EDITIONS:
        raise LayerError(f"The layer offers --edition consumer-server or dod-server (not {edition!r}): DGX OS keeps "
                         "its own desktop.")
    if plat["ubuntu"] != "24.04":
        raise LayerError(f"The Quorate layer is for DGX OS 7 / Ubuntu 24.04; this is {plat['os'] or 'not Ubuntu'}.")
    if facts["arch"] not in ("arm64", "amd64"):
        raise LayerError(f"Unknown architecture {facts['arch']}.")
    if facts["arch"] != "arm64":
        warnings.append(f"This is an {facts['arch']} machine, not a GB10: fine for trying the layer out.")
    if not plat["dgx_os"]:
        warnings.append("This is plain Ubuntu 24.04, not DGX OS: the GPU's driver and container toolkit are yours "
                        "to look after.")
    if not plat["gb10"] and facts["arch"] == "arm64":
        warnings.append(f"{plat['machine']} does not look like a GB10 machine.")
    docker = facts["docker"]
    if not docker["installed"] or not docker.get("running"):
        raise LayerError("Docker is not installed or not running. DGX OS comes with it; start it "
                         "(sudo systemctl start docker) and run the layer again.")
    if facts["nvidia_smi"] and not docker.get("nvidia"):
        warnings.append("The GPU is there but Docker cannot hand it to containers (NVIDIA Container Toolkit): the AI "
                        "apps run on the processor until it is set up (DGX OS normally has it).")
    state = facts["state"]
    if state.get("state") == "installed" and state.get("edition") not in (None, edition):
        raise LayerError(f"The layer is installed as {state['edition']}. To change the edition: "
                         "sudo quorate-layer uninstall, then install again.")
    if edition.startswith("dod-"):
        warnings.append("DOD edition on DGX OS: Quorate's DOD apps, groups and FIPS-only TLS settings in the gateway, "
                        "but DGX OS itself is not in FIPS mode and its crypto modules are not FIPS-validated "
                        "(Ubuntu Pro FIPS is a separate product). Do not put CUI on it on that basis.")
    if adopt and not facts["cipher"].get("found"):
        raise LayerError("--adopt-cipher: no CIPHER kit was found on this machine (--cipher-dir DIR names it).")
    cockpit = facts["ports"].get(COCKPIT_PORT, [])
    if cockpit and not all(e["process"] in ("systemd", "cockpit-ws", "cockpit-tls", "") for e in cockpit):
        raise LayerError(f"Port {COCKPIT_PORT} (the Control Center) is used by "
                         f"{', '.join(sorted({e['process'] for e in cockpit}))}.")
    return warnings


def holder(ports: dict, port: int) -> str | None:
    """Who listens on a port ('' when ss could not say, None when nobody)."""
    entries = ports.get(port)
    if not entries:
        return None
    return ", ".join(sorted({e["process"] for e in entries})) or "something"


def plan_ports(facts: dict, adopt: bool) -> dict:
    """{"http_port": 80 | None, "https_port": 443 | 8443, "default_upstream": ..., "why": "..."}"""
    ports, info = facts["ports"], facts["cipher"]
    gw = (facts["state"].get("gateway") or {})
    ours = {"nginx"} if facts["packages"].get("nginx") and (gw or facts["state"]) else set()
    cipher_ports = set(info.get("ports") or []) if info.get("found") else set()
    already = bool(info.get("found") and info.get("adopted"))

    def free(port: int) -> bool:
        who = holder(ports, port)
        if who is None:
            return True
        if who in ours:
            return True
        return adopt and port in cipher_ports         # CIPHER's port, about to be given up

    why = []
    http_port: int | None = 80
    if not free(80):
        http_port = None
        who = "CIPHER" if 80 in cipher_ports else holder(ports, 80)
        why.append(f"port 80 belongs to {who}: the gateway leaves it alone")
    https_port = 443
    if not free(443):
        who = "CIPHER" if 443 in cipher_ports else holder(ports, 443)
        if not free(ALT_HTTPS):
            raise LayerError(f"Ports 443 and {ALT_HTTPS} are both in use ({who}; {holder(ports, ALT_HTTPS)}): the "
                             "gateway has nowhere to listen.")
        https_port = ALT_HTTPS
        why.append(f"port 443 belongs to {who}: the gateway uses {ALT_HTTPS}")
    out = {"http_port": http_port, "https_port": https_port, "default_upstream": None, "why": "; ".join(why)}
    if already:
        out["default_upstream"] = cipher.upstream(info)
    return out


def wanted_packages(facts: dict, edition: str) -> list[str]:
    want = list(BASE_PACKAGES)
    docker = facts["docker"]
    if docker.get("installed") and not docker.get("compose"):
        want.append("docker-compose-plugin" if docker.get("package") == "docker-ce" else "docker-compose-v2")
    if edition == "consumer-server":
        want.append("tailscale")
    return [p for p in want if not facts["packages"].get(p)]


# ---------------------------------------------------------------------------------------------- the record
def load_state(host: Host) -> dict:
    data = host.read_json(STATE, {})
    return data if isinstance(data, dict) else {}


def save_state(host: Host, state: dict) -> None:
    state["version"] = __version__
    state["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    host.write_json(STATE, state, 0o644)


def _note_file(state: dict, path: str, backup: str | None, existed: bool) -> None:
    files = state.setdefault("files", {})
    if path not in files:
        files[path] = {"backup": backup, "existed": existed}


def write_tracked(host: Host, state: dict, path: str, data: str | bytes, mode: int = 0o644, what: str = "") -> None:
    existed = host.exists(path)
    backup = host.write_file(path, data, mode, backup=True, what=what or None)
    _note_file(state, path, backup, existed)


# ---------------------------------------------------------------------------------------------- install
def summary(host: Host, facts: dict, edition: str, ports: dict, packages: list[str], adopt: bool,
            warnings: list[str]) -> None:
    plat = facts["platform"]
    host.say(f"Quorate layer {__version__}: {EDITIONS[edition]} on "
             f"{'DGX OS ' + plat['dgx_os_version'] if plat['dgx_os'] else plat['os']} ({facts['arch']}, "
             f"{plat['machine']}{', kernel ' + plat['kernel'] if plat['kernel'] else ''})")
    docker = facts["docker"]
    host.detail(f"Docker {docker.get('version') or '?'} (compose {docker.get('compose') or 'missing'}), GPU in "
                f"containers: {'yes' if docker.get('nvidia') else 'no'}; DGX OS's Docker settings stay as they are")
    info = facts["cipher"]
    if info.get("found"):
        state = "answers" if info.get("running") else "is not running"
        host.detail(f"CIPHER {info.get('version') or ''} in {info['dir']} {state} (ports "
                    f"{', '.join(map(str, info.get('ports') or [])) or 'none'}): "
                    + ("it moves behind the gateway (127.0.0.1:8190), with a copy of its settings and automatic "
                       "rollback (--keep-cipher-port leaves it as it is)" if adopt and not info.get("adopted") else
                       "already behind the gateway" if info.get("adopted") else
                       "left exactly as it is (--keep-cipher-port)"))
    else:
        host.detail("No CIPHER on this machine")
    host.detail(f"Gateway: HTTPS on {ports['https_port']}, "
                + (f"HTTP on {ports['http_port']}" if ports["http_port"] else "no HTTP")
                + (f" ({ports['why']})" if ports["why"] else ""))
    host.detail("Packages to install: " + (", ".join(packages) if packages else "none (all there)"))
    host.detail("Firewall: ufw is " + ("on: Quorate opens its ports in it" if facts["ufw"]["active"] else
                                       "off: Quorate leaves it off"))
    for w in warnings:
        host.warn(w)


def tailscale_repo(host: Host, state: dict, codename: str) -> bool:
    if host.exists(TAILSCALE_LIST):
        return True
    host.say("Adding Tailscale's package repository (pkgs.tailscale.com, signed)")
    base = f"https://pkgs.tailscale.com/stable/ubuntu/{codename}"
    if host.dry_run:
        host.plan(f"download {base}.noarmor.gpg to {TAILSCALE_KEY}")
    else:
        proc = host.run(["curl", "-fsSL", "--retry", "2", "-o", str(host.path(TAILSCALE_KEY)), f"{base}.noarmor.gpg"],
                        timeout=120)
        if proc.returncode != 0:
            host.warn("Tailscale's key could not be downloaded (no internet?): Tailscale is left out for now; run the "
                      "layer again later to add it.")
            return False
        _note_file(state, TAILSCALE_KEY, None, False)
    write_tracked(host, state, TAILSCALE_LIST, f"# Tailscale for {codename} (added by the Quorate layer)\n"
                  f"deb [signed-by={TAILSCALE_KEY}] https://pkgs.tailscale.com/stable/ubuntu {codename} main\n")
    return True


def branding(host: Host, state: dict, edition: str) -> None:
    """Cockpit shows /etc/cockpit/branding before the OS's own (ID=ubuntu) branding: Quorate's login look there."""
    src = host.path(f"{BRANDING_SRC}/quorate")
    if not src.is_dir():
        host.warn(f"{BRANDING_SRC}/quorate is missing (is the quorate-layer package installed?): Cockpit keeps "
                  "Ubuntu's look")
        return
    layers = [src] + ([host.path(f"{BRANDING_SRC}/quorate-{edition}")] if edition.startswith("dod-") else [])
    files: dict[str, Any] = {}
    for folder in layers:
        if not folder.is_dir():
            continue
        for item in sorted(folder.rglob("*")):
            if item.is_file():
                files[str(item.relative_to(folder))] = item
    mine = state.get("files") or {}
    for rel, item in sorted(files.items()):
        dest = f"{BRANDING_DEST}/{rel}"
        if host.exists(dest) and dest not in mine:
            continue                  # someone else's (the compliance module's classification level, the admin's)
        data = item.read_bytes()
        if rel == "branding.css":
            name = EDITIONS[edition].replace("Quorate ", "")
            data = data.replace(b"${NAME} <b>${VARIANT}</b>", f"Quorate <b>{name}</b>".encode())
        write_tracked(host, state, dest, data, 0o644)
    host.say("Cockpit's sign-in page has the Quorate look")


def open_firewall(host: Host, state: dict, ports: dict, facts: dict) -> None:
    if not facts["ufw"]["active"]:
        return
    rules = state.setdefault("ufw_rules", [])
    wanted = [f"{COCKPIT_PORT}/tcp", f"{ports['https_port']}/tcp"] + ([f"{ports['http_port']}/tcp"]
                                                                       if ports["http_port"] else [])
    for spec in wanted:
        if spec not in rules:
            host.run(["ufw", "allow", spec, "comment", "Quorate"], change=True, timeout=60)
            rules.append(spec)
    host.say(f"ufw: opened {', '.join(wanted)}")


def apply_gateway(host: Host, route_upstream: str | None) -> bool:
    """The engine's gateway (as `quorate-setup apply --only gateway` would), with CIPHER's route."""
    from quorate.context import Context
    from quorate.engine import Engine, Lock
    from quorate.errors import SetupError
    if host.dry_run:
        host.plan("set up the gateway (nginx on the ports above" + (", CIPHER at https://cipher.<domain>)"
                                                                     if route_upstream else ")"))
        return True
    ctx = Context(root=host.root, runner=host.runner, out=host._emit)
    try:
        with Lock(ctx):
            ctx.gateway.remove_route("cipher") if not route_upstream else None
            if route_upstream:
                ctx.gateway.add_route("cipher", route_upstream, title="CIPHER", module="cipher", max_body="0",
                                      websocket=True)
            return Engine(ctx).apply({"modules": {"gateway": {"enabled": True}}}, only=["gateway"])
    except SetupError as exc:
        host.warn(str(exc))
        return False


def recommit_gateway(host: Host) -> None:
    """Write the gateway's nginx file again from layer.json (after a rollback), without CIPHER's route."""
    from quorate.context import Context
    from quorate.errors import SetupError
    if host.dry_run:
        return
    ctx = Context(root=host.root, runner=host.runner, out=host._emit)
    ctx.gateway.remove_route("cipher")
    try:
        ctx.gateway.commit()
    except SetupError as exc:
        host.warn(str(exc))
    if 80 in host.listening() and holder(host.listening(), 80) == "nginx" and \
            not (host.read_json(STATE, {}) or {}).get("gateway", {}).get("http_port"):
        host.systemctl("stop", "nginx")


def adopt(host: Host, state: dict, facts: dict) -> None:
    info = facts["cipher"]
    if info.get("adopted"):
        host.say("CIPHER is already behind the gateway")
        return
    job = cipher.Adoption(host, info)
    job.preflight(facts["ports"])
    env = cipher.parse_env(host.read_file(f"{info['dir']}/.env") or "")
    record = state.setdefault("cipher", {})
    record.update({"dir": info["dir"], "project": info.get("project"), "version": info.get("version"),
                   "original": {"CIPHER_HTTP_PORT": env.get("CIPHER_HTTP_PORT"),
                                "CIPHER_HTTPS_PORT": env.get("CIPHER_HTTPS_PORT")}})
    history = record.setdefault("history", [])
    when = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        job.move()
    except LayerError as exc:
        history.append({"at": when, "step": "adopt", "result": "rolled back", "why": str(exc)})
        record["adopted"] = False
        save_state(host, state)
        raise
    record["backup"] = job.backup
    # The gateway takes 80/443 now that CIPHER gave them up, and answers for the bare address with CIPHER.
    held = holder(facts["ports"], 443)
    https = 443 if held in (None, "nginx") or 443 in (info.get("ports") or []) else \
        (state.get("gateway") or {}).get("https_port", ALT_HTTPS)
    state["gateway"] = {"http_port": 80, "https_port": https, "default_upstream": cipher.upstream(info),
                        "why": "CIPHER is behind the gateway"}
    save_state(host, state)
    ok = apply_gateway(host, cipher.upstream(info))
    if ok and not host.dry_run:
        ok = cipher.healthy(host, "http://127.0.0.1/api/health", wait=30)
        if not ok:
            host.warn("CIPHER does not answer through the gateway (http://127.0.0.1/api/health)")
    if not ok:
        state["gateway"] = plan_ports(dict(facts, state={}), adopt=False) | {"default_upstream": None}
        save_state(host, state)
        recommit_gateway(host)
        job.rollback("the gateway did not take over")
        history.append({"at": when, "step": "adopt", "result": "rolled back", "why": "gateway"})
        record["adopted"] = False
        save_state(host, state)
        raise LayerError("The gateway could not take CIPHER's place; CIPHER was put back as it was.")
    record.update({"adopted": True, "adopted_at": when, "upstream": cipher.upstream(info)})
    history.append({"at": when, "step": "adopt", "result": "ok"})
    save_state(host, state)
    host.say("CIPHER is behind the gateway: https://cipher.<domain>, and the machine's own address as before")


def install(host: Host, edition: str, *, yes: bool = False, adopt_cipher: bool | None = None,
            keep_cipher_port: bool = False, cipher_dir: str | None = None,
            confirm: Callable[[str], bool] | None = None) -> int:
    """adopt_cipher: None (default) takes an existing CIPHER over when it is there and answers, True insists (an
    error without one), False or keep_cipher_port=True leaves it on its own ports."""
    if not host.dry_run and host.euid != 0:
        raise LayerError("Run it as root: sudo quorate-layer install --edition " + edition)
    if adopt_cipher and keep_cipher_port:
        raise LayerError("--adopt-cipher and --keep-cipher-port do not go together.")
    facts = probe(host, cipher_dir)
    strict = adopt_cipher is True
    warnings = preflight(facts, edition, strict)
    cinfo = facts["cipher"]
    adopt_cipher = strict or (adopt_cipher is None and not keep_cipher_port and bool(cinfo.get("found"))
                              and not cinfo.get("adopted"))
    if adopt_cipher and not strict:
        try:
            cipher.Adoption(host, cinfo).preflight(facts["ports"])
        except LayerError as exc:
            warnings.append(f"CIPHER stays on its own ports this time ({str(exc).replace('--adopt-cipher: ', '')}); "
                            "run install again to move it behind the gateway, or add --keep-cipher-port.")
            adopt_cipher = False
    ports = plan_ports(facts, adopt_cipher)
    packages = wanted_packages(facts, edition)
    summary(host, facts, edition, ports, packages, adopt_cipher, warnings)
    if not host.dry_run and not yes and not (confirm and confirm("Install the Quorate layer now?")):
        raise LayerError("Nothing was changed.")
    state = load_state(host)
    state.update({"schema": 1, "edition": edition, "state": "installing",
                  "installed_at": state.get("installed_at") or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                  "platform": facts["platform"], "arch": facts["arch"]})
    # The ports the gateway may use NOW (CIPHER keeps its own until it is really moved: adopt() changes this).
    state["gateway"] = plan_ports(facts, adopt=False)
    state.setdefault("packages_installed", [])
    if cinfo.get("found"):
        state.setdefault("cipher", {}).update({"dir": cinfo["dir"], "project": cinfo.get("project"),
                                               "version": cinfo.get("version")})
        state["cipher"].setdefault("adopted", bool(cinfo.get("adopted")))
        state["cipher"]["keep_port"] = bool(keep_cipher_port)
    try:
        for folder, mode in FOLDERS:
            host.mkdir(folder, mode)
        save_state(host, state)
        write_tracked(host, state, EDITION_FILE, edition + "\n")
        codename = facts["platform"]["codename"] or "noble"
        if "tailscale" in packages and not tailscale_repo(host, state, codename):
            packages.remove("tailscale")
        if host.dry_run and "tailscale" in packages and not host.exists(TAILSCALE_LIST):
            packages.remove("tailscale")      # apt cannot see it before Tailscale's repository is added
            host.plan("install tailscale from Tailscale's repository")
        if packages:
            apt.update(host)
            apt.install(host, packages)
            state["packages_installed"] = sorted(set(state["packages_installed"]) | set(packages))
            save_state(host, state)
        if host.exists(NGINX_DEFAULT) and not state.get("nginx_default_removed"):
            target = host.path(NGINX_DEFAULT)
            state["nginx_default_removed"] = str(target.readlink()) if target.is_symlink() else None
            if target.is_symlink():
                host.remove(NGINX_DEFAULT)
                host.say("Switched nginx's default site off (it is still in /etc/nginx/sites-available)")
        branding(host, state, edition)
        write_tracked(host, state, SYSCTL, SYSCTL_TEXT)
        host.run(["sysctl", "-p", str(host.path(SYSCTL))], change=True, timeout=30)
        host.run(["systemd-tmpfiles", "--create", "/usr/lib/tmpfiles.d/quorate.conf"], change=True, timeout=60)
        host.systemctl("daemon-reload")
        host.systemctl("enable", "--now", "cockpit.socket")
        host.systemctl("enable", "--now", *UNITS_NOW)
        host.systemctl("enable", *UNITS_ENABLE)
        state["units_enabled"] = UNITS_NOW + UNITS_ENABLE
        save_state(host, state)
        if adopt_cipher:
            try:
                adopt(host, state, facts)
            except LayerError as exc:
                if strict:
                    raise
                host.warn(f"{exc} The rest of the layer is installed; run install again to retry, or add "
                          "--keep-cipher-port.")
        open_firewall(host, state, state["gateway"], facts)
        save_state(host, state)
        host.run(["/usr/libexec/quorate/quorate-heal", "--summary-only"], change=True, timeout=300)
    except LayerError as exc:
        state["state"] = "failed"
        state["error"] = str(exc)
        if not host.dry_run:
            save_state(host, state)
        raise
    state["state"] = "installed"
    state.pop("error", None)
    if host.dry_run:
        host.say("Dry run: nothing was changed (the lines starting with 'would' are what install does).")
        return 0
    save_state(host, state)
    from quorate.net import lan
    address = lan(host).get("address") or "<this machine>"
    host.say(f"Done. Finish the setup in a browser: https://{address}:{COCKPIT_PORT} -> sign in as your DGX OS "
             "user -> Quorate")
    return 0


# ---------------------------------------------------------------------------------------------- status
def status(host: Host) -> dict:
    facts = probe(host)
    state = facts["state"]
    out = {"layer": {"version": __version__, "installed": state.get("state") == "installed",
                     "state": state.get("state") or "not installed", "edition": state.get("edition"),
                     "gateway": state.get("gateway"), "packages_installed": state.get("packages_installed", [])},
           "platform": facts["platform"], "arch": facts["arch"], "hardware": facts["hardware"],
           "docker": facts["docker"], "ufw": facts["ufw"], "cipher": facts["cipher"]}
    if facts["cipher"].get("found"):
        out["cipher"]["answers"] = cipher.healthy(host, facts["cipher"]["health_url"])
        out["cipher"]["record"] = state.get("cipher")
    out["services"] = {u: host.unit_active(u) for u in ("cockpit.socket", "nginx", "quorate-heal.timer", "docker")}
    return out


def print_status(host: Host, data: dict) -> None:
    layer, plat = data["layer"], data["platform"]
    host.say(f"Quorate layer {layer['version']}: {layer['state']}"
             + (f" ({EDITIONS.get(layer['edition'] or '', layer['edition'])})" if layer.get("edition") else ""))
    host.detail(f"{'DGX OS ' + plat['dgx_os_version'] if plat['dgx_os'] else plat['os']} on {plat['machine']} "
                f"({data['arch']}), kernel {plat['kernel'] or '?'}")
    for unit, on in data["services"].items():
        host.detail(f"{unit}: {'running' if on else 'not running'}")
    gw = layer.get("gateway") or {}
    if gw:
        host.detail(f"Gateway ports: HTTPS {gw.get('https_port')}, HTTP {gw.get('http_port') or 'not used'}"
                    + (f" ({gw['why']})" if gw.get("why") else ""))
    info = data["cipher"]
    if info.get("found"):
        host.detail(f"CIPHER {info.get('version')} in {info['dir']}: "
                    f"{'answers' if info.get('answers') else 'does not answer'}, "
                    f"{'behind the gateway' if info.get('adopted') else 'on its own ports'}")


# ---------------------------------------------------------------------------------------------- uninstall
def uninstall(host: Host, *, yes: bool = False, remove_packages: bool = False, purge: bool = False,
              confirm: Callable[[str], bool] | None = None) -> int:
    if not host.dry_run and host.euid != 0:
        raise LayerError("Run it as root: sudo quorate-layer uninstall")
    state = load_state(host)
    if not state or state.get("state") == "uninstalled":
        host.say("The Quorate layer is not installed here; nothing to do.")
        return 0
    host.say("Taking the Quorate layer off: " + ", ".join(
        x for x in ["CIPHER back on its own ports" if (state.get("cipher") or {}).get("adopted") else "",
                    "Quorate's services and settings", "the packages it installed" if remove_packages else "",
                    "ALL Quorate data in /etc/quorate (secrets, certificates) and /var/lib/quorate" if purge else ""]
        if x))
    if not host.dry_run and not yes and not (confirm and confirm("Take the Quorate layer off now?")):
        raise LayerError("Nothing was changed.")
    problems = []
    record = state.get("cipher") or {}
    if record.get("adopted"):
        info = cipher.detect(host, record.get("dir"))
        if host.exists(NGINX_CONF):
            write_tracked(host, state, NGINX_CONF + ".layer-off", host.read_bytes(NGINX_CONF) or b"")
            host.remove(NGINX_CONF)
        host.systemctl("stop", "nginx")
        if cipher.move_back(host, info, record.get("original") or {}):
            record["adopted"] = False
            record.setdefault("history", []).append({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "step": "move back",
                                                     "result": "ok"})
        else:
            problems.append("CIPHER did not answer after it was put back on its own ports")
    for unit in reversed(state.get("units_enabled") or UNITS_NOW + UNITS_ENABLE):
        host.systemctl("disable", "--now", unit)
    if host.exists(NGINX_CONF):
        host.remove(NGINX_CONF)
    if state.get("nginx_default_removed"):
        host.symlink(state["nginx_default_removed"], NGINX_DEFAULT)
    if "nginx" in (state.get("packages_installed") or []):
        host.systemctl("disable", "--now", "nginx")
    elif host.unit_active("nginx"):
        host.systemctl("reload", "nginx")
    for path, info in sorted((state.get("files") or {}).items()):
        if path == EDITION_FILE:
            continue
        backup = info.get("backup")
        if backup and host.exists(backup):
            host.copy(backup, path)
            host.remove(backup)
        elif not info.get("existed"):
            host.remove(path)
    host.prune(BRANDING_DEST)
    if host.exists(COCKPIT_DROPIN):
        host.remove(COCKPIT_DROPIN)
    for spec in state.get("ufw_rules") or []:
        host.run(["ufw", "delete", "allow", spec], change=True, timeout=60)
    host.systemctl("daemon-reload")
    if remove_packages:
        apt.remove(host, [p for p in state.get("packages_installed") or []])
        for path in (TAILSCALE_LIST, TAILSCALE_KEY):
            host.remove(path)
    host.remove(EDITION_FILE)
    if purge:
        for folder in ("/etc/quorate", "/var/lib/quorate", "/var/log/quorate"):
            if host.path(folder).is_dir():
                if host.dry_run:
                    host.plan(f"delete {folder}")
                else:
                    shutil.rmtree(host.path(folder))
    else:
        state.update({"state": "uninstalled", "uninstalled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        if not host.dry_run:
            save_state(host, state)
    if host.dry_run:
        host.say("Dry run: nothing was changed.")
        return 0
    host.say("The Quorate layer is off. Apps you set up in the Control Center (/srv/stacks) keep running; their "
             "data stays. 'sudo apt remove quorate-layer' removes its files.")
    for p in problems:
        host.warn(p)
    return 1 if problems else 0


def dumps(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, default=str)
