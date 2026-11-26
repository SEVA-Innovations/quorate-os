"""AI devices (blueprint 1.3): other machines added as AI workers - another Halo box, a GB10, a Linux or Windows PC
with a GPU. Owner: S7. The device runs a setup (downloaded, or from a USB drive) that scans it, installs drivers and
a runtime, and joins this Quorate with a one-time join code; its models are then served through S3's single endpoint
(the AI router reaches each worker over mutual TLS).

  apply      the workers' certificate authority and the router's client certificate (/etc/quorate/ai-devices,
             0700), the join service (quorate-ai-join.service on 127.0.0.1:8018) behind the gateway at
             https://ai-join.<domain>, and the generic setup files the devices download (no secrets in them)
  actions    list_workers, add_worker {name, os} -> url + qr + secret (the join code, shown once), remove_worker {id},
             worker_status {id?} (asks each worker over mTLS), cancel_join {token_id}, setup_file {os},
             usb_bundle {target, os, include_code}
  provider   ctx.provider("ai-devices"): workers(ctx, online_only=True), client_tls(ctx), worker(ctx, id)

DOD editions: workers only from the LAN networks set here (or the IPsec subnet), in FIPS mode, Linux only unless the
administrator allows Windows; worker setups install from driver packs unless online installs are allowed.
docs/decisions/ai-drivers.md (section 6) has the protocol.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import ssl
import time
from pathlib import Path
from typing import Any

from quorate import gateway as gw
from quorate.module import Module, SetupError
from quorate.modules import _ai_join as join
from quorate.net import lan
from quorate.schema import field, info, warning

STATE_DIR = "/etc/quorate/ai-devices"
UNIT = "quorate-ai-join.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
JOIN_PORT = 8018                                 # blueprint 3.5: AI 8000-8019 (S3: tell S7 if it clashes)
ROUTE = "ai-join"
WORKER_PORT = 8443
INSTALLED_SERVICE = "/usr/lib/quorate/python/quorate/modules/_ai_join.py"
WORKER_SRC = "/usr/share/quorate/ai-worker"      # rpms/quorate-ai-worker.spec installs src/ai-worker here
SETUP_FILES = {"linux": "quorate-ai-worker.sh", "windows": "quorate-ai-worker.ps1"}
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,59}$")
# The runtimes a worker sets up, pinned (blueprint 3.5); S3 may override these through join.json "runtimes".
RUNTIMES = {
    "vllm": {"image": "docker.io/vllm/vllm-openai:v0.34.0", "port": 8000},
    "llama.cpp-vulkan": {"image": "ghcr.io/ggml-org/llama.cpp:server-vulkan-b12723", "port": 8080},
    "llama.cpp-rocm": {"image": "ghcr.io/ggml-org/llama.cpp:server-rocm-b12723", "port": 8080},
    "llama.cpp-cuda": {"image": "ghcr.io/ggml-org/llama.cpp:server-cuda-b12723", "port": 8080},
    "llama.cpp-cpu": {"image": "ghcr.io/ggml-org/llama.cpp:server-b12723", "port": 8080},
    "lemonade": {"version": "11.9.0", "port": 13305},
}

UNIT_TEXT = f"""# Made by Quorate Setup (AI devices): the join service AI worker devices talk to, behind the gateway at
# https://{ROUTE}.<domain>. It listens on loopback only and makes no connections of its own.
[Unit]
Description=Quorate AI devices: join service
After=network-online.target

[Service]
ExecStart=/usr/bin/python3 -I {INSTALLED_SERVICE} --state {STATE_DIR} --listen 127.0.0.1:{JOIN_PORT}
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths={STATE_DIR}
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
IPAddressDeny=any
IPAddressAllow=localhost
CapabilityBoundingSet=
SystemCallFilter=@system-service
UMask=0077

[Install]
WantedBy=multi-user.target
"""


def worker_sources() -> Path:
    env = os.environ.get("QUORATE_AI_WORKER_SRC")
    if env:
        return Path(env)
    checkout = Path(__file__).resolve().parents[2] / "ai-worker"
    if checkout.is_dir():
        return checkout
    return Path(WORKER_SRC)


def ca_pin(pem: str) -> str:
    """SHA-256 of the certificate (DER), lower-case hex: what `openssl x509 -fingerprint -sha256` shows."""
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()


def colon(pin: str) -> str:
    return ":".join(pin[i:i + 2] for i in range(0, len(pin), 2)).upper()


def _safe(value: Any) -> str:
    text = str(value)
    if "'" in text or "\n" in text or "\r" in text:
        raise SetupError(f"{text!r} cannot go into a setup file (a bug in Quorate)")
    return text


def config_block(kind: str, cfg: dict, ca_pem: str) -> str:
    """The lines between '# BEGIN quorate-join' and '# END quorate-join' of a setup file."""
    keys = [("SERVER", "server_address"), ("JOIN_HOST", "join_host"), ("DOMAIN", "domain"), ("CA_SHA256", "ca_sha256"),
            ("DOD", "dod"), ("ALLOW_ONLINE", "allow_online"), ("FIPS_REQUIRED", "fips_required"),
            ("WORKER_PORT", "worker_port"), ("HEARTBEAT", "heartbeat")]
    pem = ca_pem.strip()
    if kind == "linux":
        lines = ["# BEGIN quorate-join (written by the Quorate that handed out this file; no secrets)"]
        for name, key in keys:
            value = cfg.get(key)
            value = ("1" if value else "0") if isinstance(value, bool) else value
            lines.append(f"QUORATE_{name}='{_safe(value)}'")
        lines += [f"QUORATE_CA_PEM='{pem}'", "# END quorate-join"]
        return "\n".join(lines)
    lines = ["# BEGIN quorate-join (written by the Quorate that handed out this file; no secrets)"]
    for name, key in keys:
        value = cfg.get(key)
        value = ("1" if value else "0") if isinstance(value, bool) else value
        ps = "Quorate" + "".join(p.title() for p in name.split("_"))
        lines.append(f"${ps} = '{_safe(value)}'")
    lines += ["$QuorateCaPem = @'", *pem.splitlines(), "'@", "# END quorate-join"]
    return "\r\n".join(lines)


def render_setup(kind: str, cfg: dict, ca_pem: str, src: Path | None = None) -> bytes:
    """A device's setup file: the template from src/ai-worker with this Quorate's block. Linux: one file, the
    shell part followed by the Python agent. Windows: CRLF, ASCII."""
    src = src or worker_sources()
    if kind == "linux":
        sh = (src / "linux" / "quorate-ai-worker.sh").read_text()
        agent = (src / "linux" / "quorate_ai_worker.py").read_text()
        text = _replace_block(sh, config_block("linux", cfg, ca_pem), "\n")
        return (text.rstrip("\n") + "\n" + agent.rstrip("\n") + "\nQUORATE_AGENT_END\n").encode()
    if kind == "windows":
        ps1 = (src / "windows" / "quorate-ai-worker.ps1").read_bytes().decode("ascii")
        text = _replace_block(ps1, config_block("windows", cfg, ca_pem), "\r\n")
        return text.encode("ascii")
    if kind == "windows.cmd":
        return (src / "windows" / "quorate-ai-worker.cmd").read_bytes()
    raise SetupError(f"No setup for {kind!r}")


def _replace_block(text: str, block: str, nl: str) -> str:
    begin = text.find("# BEGIN quorate-join")
    end = text.find("# END quorate-join")
    if begin < 0 or end < begin:
        raise SetupError("The worker setup template has no quorate-join block (a bug in Quorate)")
    end += len("# END quorate-join")
    return text[:begin] + block + text[end:]


def online(worker: dict, now: float | None = None) -> bool:
    beat = int(worker.get("heartbeat_seconds") or 30)
    return (now or time.time()) - float(worker.get("last_seen") or 0) <= max(3 * beat, 180)


def public_worker(worker: dict, now: float | None = None) -> dict:
    """What the Control Center and S3 may see (never the bearer hash)."""
    out = {k: worker.get(k) for k in ("id", "name", "server_name", "address", "port", "os", "hardware", "runtime",
                                      "models", "fips", "joined_at", "last_seen", "state", "load")}
    out["online"] = online(worker, now)
    out["endpoint"] = f"https://{worker.get('server_name')}:{worker.get('port')}/v1"
    out["cert_not_after"] = (worker.get("cert") or {}).get("not_after")
    return out


class WorkerProvider:
    """ctx.provider("ai-devices") for S3's AI router."""

    def __init__(self, module: AiDevices) -> None:
        self.module = module

    def workers(self, ctx: Any, online_only: bool = True) -> list[dict]:
        now = time.time()
        found = [public_worker(w, now) for w in join.Store(ctx.path(STATE_DIR)).workers().values()]
        return [w for w in found if w["online"] or not online_only]

    def worker(self, ctx: Any, worker_id: str) -> dict | None:
        w = join.Store(ctx.path(STATE_DIR)).workers().get(worker_id)
        return public_worker(w) if w else None

    def client_tls(self, ctx: Any) -> dict:
        """Files the router uses: connect to worker["address"]:worker["port"] with SNI and name check
        worker["server_name"], present cert/key, trust only ca."""
        return {"ca": f"{STATE_DIR}/ca.crt", "cert": f"{STATE_DIR}/router.crt", "key": f"{STATE_DIR}/router.key",
                "fips": ctx.is_dod}


class AiDevices(Module):
    id = "ai-devices"
    title = "AI devices"
    summary = "Add other machines with a GPU or NPU as AI workers; their models are served through this Quorate."
    group = "AI"
    order = 58
    requires = ("gateway",)
    optional = True
    default_enabled = False

    # ------------------------------------------------------------------------------------------ settings
    def settings(self, ctx: Any) -> dict:
        c = dict(ctx.store.config(self.id))
        dod = ctx.is_dod
        return {"token_minutes": int(c.get("token_minutes") or (30 if dod else 60)),
                "worker_port": int(c.get("worker_port") or WORKER_PORT),
                "allow_online": bool(c.get("allow_online", not dod)),
                "allow_windows": bool(c.get("allow_windows", not dod)),
                "allow_non_fips": bool(c.get("allow_non_fips", False)),
                "lan_networks": [n for n in c.get("lan_networks") or [] if n]}

    def schema(self, ctx):
        dod = ctx.is_dod
        fields = [
            info("Another Halo box, a GB10, or a Linux or Windows PC with a GPU can work for this Quorate: run the "
                 "setup it gets from AI hardware > Add an AI device. Its models then show up next to this server's."),
            field("token_minutes", "number", "A join code works for", default=30 if dod else 60, min=5, max=1440,
                  unit="minutes", help="Each code works once; make a new one for every device."),
            field("worker_port", "number", "Port the workers listen on", default=WORKER_PORT, min=1024, max=65535,
                  help="Only this Quorate can use it: the workers ask for its certificate."),
            field("allow_online", "toggle", "Worker setups may download from the internet", default=not dod,
                  help="Off: the setups install from the driver pack on this Quorate or a USB drive."),
        ]
        if dod:
            fields += [
                field("lan_networks", "list", "Networks AI devices may join from", item_type="cidr",
                      default=[lan(ctx).get("network")] if lan(ctx).get("network") else [],
                      help="Your LAN and the IPsec subnet. Workers outside them are refused."),
                field("allow_windows", "toggle", "Allow Windows AI devices", default=False),
                warning("Windows devices use nginx's own OpenSSL, which is not FIPS-validated: only for non-CUI work.",
                        key="win-fips", when={"key": "allow_windows", "truthy": True}),
                field("allow_non_fips", "toggle", "Allow devices that are not in FIPS mode", default=False,
                      help="Off: a device must run with fips=1 (EL 10 in FIPS mode). DGX OS has no FIPS mode."),
                info("Traffic to the workers uses FIPS-approved TLS only (TLS 1.2/1.3, ECDHE with AES-GCM, P-256/P-384)."),
            ]
        return {"fields": fields, "default_enabled": False}

    # ------------------------------------------------------------------------------------------ apply
    def can_make_certs(self, ctx: Any) -> bool:
        return not ctx.dry_run or "openssl" in getattr(ctx.runner, "real", ())

    def join_config(self, ctx: Any, choices: dict | None = None) -> dict:
        s = {**self.settings(ctx), **{k: v for k, v in (choices or {}).items() if k in
                                     ("token_minutes", "worker_port", "allow_online", "allow_windows",
                                      "allow_non_fips", "lan_networks")}}
        ca_pem = ctx.read_file(gw.CA_CERT) or ""
        net = lan(ctx)
        return {"domain": ctx.domain, "join_host": ctx.fqdn(ROUTE), "server_name": ctx.hostname(),
                "server_address": net.get("address") or "", "ca_sha256": ca_pin(ca_pem) if ca_pem else "",
                "dod": ctx.is_dod, "fips_required": ctx.is_dod and not s["allow_non_fips"],
                "allow_windows": bool(s["allow_windows"]), "allow_online": bool(s["allow_online"]),
                "lan_networks": s["lan_networks"] if ctx.is_dod else [], "worker_port": int(s["worker_port"]),
                "heartbeat": join.HEARTBEAT, "runtimes": RUNTIMES}

    def apply(self, ctx, choices):
        if ctx.which("openssl") is None:
            raise SetupError("openssl is not installed, so the AI devices' certificates cannot be made.")
        ctx.mkdir(STATE_DIR, 0o700)
        if self.can_make_certs(ctx):
            if join.ensure_ca(ctx.path(STATE_DIR), ctx.domain, run=_run_adapter(ctx)):
                ctx.say("Made the AI devices' certificate authority (ECDSA P-384) and the AI router's certificate")
        else:
            ctx.detail("Dry run: the AI devices' certificate authority is not made")
        if self.can_make_certs(ctx) and ctx.gateway.enabled and not ctx.exists(gw.CA_CERT):
            # The setups carry the gateway's CA; on the first setup it is made at the end, so make it now.
            ctx.gateway.ca.ensure(ctx.gateway.domains, ctx.hostname())
        cfg = self.join_config(ctx, choices)
        ctx.write_json(f"{STATE_DIR}/join.json", cfg, mode=0o600)
        ca_pem = ctx.read_file(gw.CA_CERT)
        if ca_pem:
            ctx.mkdir(f"{STATE_DIR}/setup", 0o700)
            for kind, name in (("linux", "quorate-ai-worker.sh"), ("windows", "quorate-ai-worker.ps1"),
                               ("windows.cmd", "quorate-ai-worker.cmd")):
                data = render_setup(kind, cfg, ca_pem)
                path = ctx.path(f"{STATE_DIR}/setup/{name}")
                if not path.is_file() or path.read_bytes() != data:
                    path.write_bytes(data)
                    os.chmod(path, 0o600)
        else:
            ctx.warn("AI devices: this server's certificate authority is not there yet (Names and certificates), so "
                     "the device setups wait until it is.")
        changed = ctx.write_file(UNIT_FILE, UNIT_TEXT, 0o644)
        if changed:
            ctx.systemctl("daemon-reload")
        if changed or not ctx.unit_active(UNIT):
            ctx.systemctl("enable", "--now", UNIT)
            if changed:
                ctx.systemctl("restart", UNIT)
        ctx.gateway.add_route(ROUTE, f"http://127.0.0.1:{JOIN_PORT}", title="AI devices (join)", max_body="1m",
                              websocket=False, timeout=120)
        if not ctx.gateway.enabled:
            ctx.warn("AI devices join through the gateway: turn on Names and certificates.")
        workers = join.Store(ctx.path(STATE_DIR)).workers()
        ctx.detail(f"AI devices: {len(workers)} joined; devices join at https://{ctx.fqdn(ROUTE)}")

    def disable(self, ctx):
        ctx.systemctl("disable", "--now", UNIT)
        ctx.detail("AI devices: the join service is off; joined workers stay listed (remove them to forget them)")

    # ------------------------------------------------------------------------------------------ status, health
    def status(self, ctx):
        store = join.Store(ctx.path(STATE_DIR))
        now = time.time()
        ca = ctx.read_file(f"{STATE_DIR}/ca.crt")
        return {"join_url": f"https://{ctx.fqdn(ROUTE)}", "service": ctx.unit_active(UNIT) if ctx.exists(UNIT_FILE) else None,
                "ca_sha256": ca_pin(ca) if ca else None, "settings": self.settings(ctx),
                "workers": [public_worker(w, now) for w in store.workers().values()],
                "pending": [{k: t.get(k) for k in ("id", "name", "os", "expires")} for t in store.pending_tokens()]}

    def health(self, ctx):
        if not ctx.exists(UNIT_FILE):
            return None
        ok = ctx.unit_active(UNIT)
        workers = join.Store(ctx.path(STATE_DIR)).workers().values()
        up = sum(1 for w in workers if online(w))
        return {"ok": ok, "detail": "" if ok else "the AI devices' join service is not running",
                "services": [{"name": "AI devices (join)", "ok": ok, "unit": UNIT}],
                "public": {"workers": len(list(join.Store(ctx.path(STATE_DIR)).workers())), "online": up}}

    def providers(self, ctx):
        return {"ai-devices": WorkerProvider(self)}

    # ------------------------------------------------------------------------------------------ actions
    def actions(self):
        return {"list_workers": self.list_workers, "add_worker": self.add_worker, "remove_worker": self.remove_worker,
                "worker_status": self.worker_status, "cancel_join": self.cancel_join, "setup_file": self.setup_file,
                "usb_bundle": self.usb_bundle}

    def _ready(self, ctx) -> dict:
        cfg = ctx.read_json(f"{STATE_DIR}/join.json", None)
        if not cfg:
            raise SetupError("Turn on AI devices first (Setup > AI devices), then add the device.")
        if not cfg.get("ca_sha256"):
            raise SetupError("This server has no certificate authority yet: turn on Names and certificates first.")
        return cfg

    def list_workers(self, ctx, payload):
        status = self.status(ctx)
        return {"ok": True, "values": {"workers": status["workers"], "pending": status["pending"]}}

    def add_worker(self, ctx, payload):
        cfg = self._ready(ctx)
        name = str((payload or {}).get("name") or "").strip()
        kind = str((payload or {}).get("os") or "linux").lower()
        if not NAME.match(name):
            raise SetupError("Give the device a name (letters, digits, spaces, at most 60).")
        if kind not in SETUP_FILES:
            raise SetupError("The device is a Linux or a Windows machine.")
        if kind == "windows" and not cfg.get("allow_windows"):
            raise SetupError("Windows AI devices are off on this Quorate (DOD: only for non-CUI work, when allowed).")
        minutes = self.settings(ctx)["token_minutes"]
        tok, code = join.Store(ctx.path(STATE_DIR)).add_token(name, kind, minutes, by=ctx.user or "")
        url = f"https://{cfg['join_host']}/v1/setup/{kind}"
        ip = cfg.get("server_address") or ctx.hostname()
        values = {"token_id": tok["id"], "name": name, "os": kind, "minutes": minutes,
                  "expires_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(tok["expires"])),
                  "setup_url": url, "ca_sha256": cfg["ca_sha256"], "ca_fingerprint": colon(cfg["ca_sha256"]),
                  "filename": SETUP_FILES[kind]}
        if kind == "linux":
            values["command"] = (
                f"curl -fsSo quorate-ca.crt http://{ip}/quorate-ca.crt && openssl x509 -in quorate-ca.crt -noout "
                f"-fingerprint -sha256 | grep -qi '{colon(cfg['ca_sha256'])}' && curl -fsS --cacert quorate-ca.crt "
                f"--resolve {cfg['join_host']}:443:{ip} -o quorate-ai-worker.sh {url} && sudo bash quorate-ai-worker.sh")
        return {"ok": True, "secret": code, "secret_label": "Join code (works once, for " + str(minutes) + " minutes)",
                "url": url, "url_label": "The setup for this device", "qr": url,
                "qr_label": "Open on the device", "values": values,
                "message": f"Run the setup on {name}; it asks for this join code once."}

    def cancel_join(self, ctx, payload):
        tid = str((payload or {}).get("token_id") or "")
        ok = join.Store(ctx.path(STATE_DIR)).cancel_token(tid)
        return {"ok": ok, "message": "The join code no longer works." if ok else "There is no such join code."}

    def remove_worker(self, ctx, payload):
        wid = str((payload or {}).get("id") or "")
        if not join.WORKER_ID.match(wid):
            raise SetupError("Which AI device? (its id)")
        gone = join.Store(ctx.path(STATE_DIR)).remove_worker(wid)
        if not gone:
            return {"ok": False, "message": "There is no such AI device."}
        revoked = ctx.read_json(f"{STATE_DIR}/revoked.json", []) or []
        revoked.append({"id": wid, "serial": (gone.get("cert") or {}).get("serial"), "at": int(time.time())})
        ctx.write_json(f"{STATE_DIR}/revoked.json", revoked[-1000:], mode=0o600)
        return {"ok": True, "message": f"{gone.get('name')} is no longer an AI device of this Quorate. Its next report "
                                       "tells it so, and it stops serving."}

    def worker_status(self, ctx, payload):
        """Ask the workers over mTLS (the router's certificate) how they are; read-only."""
        wid = str((payload or {}).get("id") or "")
        store = join.Store(ctx.path(STATE_DIR))
        found = [w for w in store.workers().values() if not wid or w["id"] == wid]
        if wid and not found:
            return {"ok": False, "message": "There is no such AI device."}
        out = []
        for w in found:
            pub = public_worker(w)
            pub["probe"] = self.probe(ctx, w)
            out.append(pub)
        healthy = sum(1 for w in out if w["probe"].get("ok"))
        return {"ok": True, "message": f"{healthy} of {len(out)} AI devices answer.", "values": {"workers": out}}

    def probe(self, ctx, worker: dict) -> dict:
        name, port, addr = worker.get("server_name"), int(worker.get("port") or WORKER_PORT), worker.get("address")
        if not (name and addr and join.is_lan(str(addr))):
            return {"ok": False, "detail": "no LAN address"}
        cmd = ["curl", "-fsS", "--max-time", "5", "--cacert", str(ctx.path(f"{STATE_DIR}/ca.crt")), "--cert",
               str(ctx.path(f"{STATE_DIR}/router.crt")), "--key", str(ctx.path(f"{STATE_DIR}/router.key")),
               "--resolve", f"{name}:{port}:{addr}", f"https://{name}:{port}/quorate/health"]
        if ctx.is_dod:
            cmd[1:1] = ["--tlsv1.2", "--ciphers", "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-AES128-GCM-SHA256"]
        proc = ctx.run(cmd, check=False, timeout=10)
        if proc.returncode != 0:
            return {"ok": False, "detail": " ".join((proc.stderr or "").split())[:160] or f"curl exit {proc.returncode}"}
        try:
            health = json.loads(proc.stdout or "{}")
        except ValueError:
            return {"ok": False, "detail": "the worker's answer is not JSON"}
        return {"ok": bool(health.get("ok", True)), "health": join._clean(health)}

    def setup_file(self, ctx, payload):
        """The setup for a device (no secret), for the Control Center's Download button."""
        self._ready(ctx)
        kind = str((payload or {}).get("os") or "linux").lower()
        names = {"linux": "quorate-ai-worker.sh", "windows": "quorate-ai-worker.ps1", "windows.cmd": "quorate-ai-worker.cmd"}
        if kind not in names:
            raise SetupError("Linux or Windows?")
        data = ctx.path(f"{STATE_DIR}/setup/{names[kind]}")
        if not data.is_file():
            raise SetupError("The device setups are not made yet: press Apply on AI devices once more.")
        raw = data.read_bytes()
        return {"ok": True, "values": {"filename": names[kind], "content_b64": base64.b64encode(raw).decode(),
                                       "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}}

    def usb_bundle(self, ctx, payload):
        """Write the device setups (and, when asked, a new join code) to a USB drive, with the worker driver packs
        this Quorate has, for a device without network access to the Quorate yet."""
        cfg = self._ready(ctx)
        target = str((payload or {}).get("target") or "")
        if not re.match(r"^/(run/media|media|mnt)/[^/]+(/[^/]+)*$", target) or ".." in target.split("/"):
            raise SetupError("Choose the USB drive (a folder under /run/media).")
        if not ctx.path(target).is_dir():
            raise SetupError("That USB drive is not there any more.")
        dest = f"{target}/quorate-ai-worker"
        ctx.mkdir(dest)
        for kind, name in (("linux", "quorate-ai-worker.sh"), ("windows", "quorate-ai-worker.ps1"),
                           ("windows.cmd", "quorate-ai-worker.cmd")):
            src = ctx.path(f"{STATE_DIR}/setup/{name}")
            if src.is_file():
                ctx.path(f"{dest}/{name}").write_bytes(src.read_bytes())
        readme = ("Quorate AI worker setup\r\n\r\nLinux: sudo bash quorate-ai-worker.sh\r\n"
                  "Windows: double-click quorate-ai-worker.cmd (it asks for administrator rights)\r\n\r\n"
                  f"It joins the Quorate at {cfg['join_host']} ({cfg.get('server_address')}); the certificate it "
                  f"trusts has the SHA-256 fingerprint\r\n{colon(cfg['ca_sha256'])}\r\n")
        ctx.path(f"{dest}/README.txt").write_text(readme)
        packs = []
        from quorate.modules import ai_drivers as ad
        for pack in ad.find_packs(ctx):
            s = pack["summary"]
            if s.get("installed") and (s.get("base") == "windows" or "windows-worker" in s.get("components", [])):
                ctx.run(["cp", "-a", "--", pack["path"], f"{dest}/driver-pack-{s['id']}"], timeout=1800)
                packs.append(s["id"])
        result = {"ok": True, "message": f"The AI device setup is on the drive ({dest})."
                                         + (f" Driver packs: {', '.join(packs)}." if packs else ""),
                  "values": {"folder": dest, "packs": packs}}
        if (payload or {}).get("include_code"):
            kind = str((payload or {}).get("os") or "linux").lower()
            name = str((payload or {}).get("name") or "USB device").strip()[:60] or "USB device"
            tok, code = join.Store(ctx.path(STATE_DIR)).add_token(name, kind if kind in SETUP_FILES else "",
                                                                  self.settings(ctx)["token_minutes"], by=ctx.user or "")
            code_file = ctx.path(f"{dest}/join-code.txt")
            code_file.write_text(code + "\n")
            os.chmod(code_file, 0o600)
            result.update(secret=code, secret_label="Join code (also in join-code.txt on the drive; works once)")
            result["values"]["token_id"] = tok["id"]
        return result


def _run_adapter(ctx: Any):
    """_ai_join calls run(cmd, capture_output=True, input=bytes, timeout=...) like subprocess.run; in a dry run
    with real openssl the FakeRunner runs it, otherwise it records the command."""
    import subprocess

    def run(cmd, capture_output=True, input=None, timeout=60):  # noqa: A002
        if not ctx.dry_run:
            return subprocess.run(cmd, capture_output=True, input=input, timeout=timeout)
        proc = ctx.runner.run(cmd, input=input.decode() if isinstance(input, bytes) else input, timeout=timeout)
        out = proc.stdout.encode() if isinstance(proc.stdout, str) else (proc.stdout or b"")
        err = proc.stderr.encode() if isinstance(proc.stderr, str) else (proc.stderr or b"")
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    return run
