"""CIPHER inside Quorate: SEVA Innovations' offline audio/video capture and AI analysis platform, installed from a
CIPHER kit into /srv/cipher and run with CIPHER's own scripts (never changed), behind the Quorate gateway at
https://cipher.<domain>. On by default in the DOD editions, a choice in the consumer ones.

What Quorate does around CIPHER (docs/decisions/cipher.md has the reasons):
  * installs the kit (the quorate-cipher package's zip, or one the person names) the first time; updates only when
    asked (action "update", run in the background with CIPHER's own `update`, which keeps every recording, account
    and setting and puts the old version back when the new one does not start)
  * sets CIPHER's .env the way CIPHER's own scripts do (kit_env_put): web front door on 127.0.0.1:8190, the first
    administrator made in the browser with the setup code (shown once in the Control Center, never logged), GPU
    and AI per machine, live video (WebRTC) and GoPro streams as chosen
  * adds docker-compose.user.yml (CIPHER's hook for local additions): labels so Quorate Heal leaves CIPHER's
    containers to CIPHER's own self-repair, and WebRTC on loopback when live video is off
  * loads CIPHER's prebuilt images from the offline install image when they are there (DOD offline images)
  * Quorate Heal runs CIPHER's own host-side self-repair check (instead of CIPHER's cron entry)
  * capture-station accounts for the logins module (blueprint 3.9a: add_capture_account)
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from quorate import paths
from quorate.module import Module, SetupError
from quorate.modules import _cipher_kit as kit
from quorate.net import lan
from quorate.platform import ALL_EDITIONS
from quorate.schema import field, info, option, warning
from quorate.stacks import images_on_disk

FOLDER_PREFIXES = ("/srv/", "/opt/", "/data/", "/mnt/", "/home/", "/var/lib/")

# CIPHER's first start on a machine without its images (an online install image, the Quorate Master): CIPHER's own
# start script builds them from its Dockerfiles and downloads its models. What that reaches, read from CIPHER 0.20.1's
# Dockerfiles and compose files (26 Nov 2026), every name over HTTPS (port 443). The offline DOD image carries the
# images (build/cipher-images.sh) and needs none of it.
ONLINE_SOURCES = (
    ("Docker Hub (CIPHER's base images, PostgreSQL, Redis, Ollama, Caddy, MediaMTX)",
     ("registry-1.docker.io", "auth.docker.io", "production.cloudflare.docker.com")),
    ("Debian and Alpine packages inside the images", ("deb.debian.org", "dl-cdn.alpinelinux.org")),
    ("Python packages", ("pypi.org", "files.pythonhosted.org", "download.pytorch.org")),
    ("The web app's packages (npm)", ("registry.npmjs.org",)),
    ("ONNX Runtime (NuGet)", ("api.nuget.org",)),
    ("The chat model (Ollama, mistral:7b)", ("registry.ollama.ai",)),
    ("The speech models (Hugging Face)", ("huggingface.co", "cdn-lfs.hf.co", "cas-bridge.xethub.hf.co")),
)
ONLINE_SOURCES_NVIDIA = (
    ("NVIDIA CUDA and Ubuntu packages inside the GPU images",
     ("developer.download.nvidia.com", "archive.ubuntu.com", "security.ubuntu.com", "ports.ubuntu.com")),
    ("CTranslate2's source (GitHub, ARM64 GPU images)", ("github.com", "codeload.github.com")),
)
ONLINE_PROBES = ("registry-1.docker.io", "deb.debian.org", "pypi.org", "huggingface.co")


def online_needs(gpu: str) -> dict:
    """What CIPHER's first start needs from the internet when its images are not on the machine."""
    nvidia = gpu == "nvidia"
    sources = ONLINE_SOURCES + (ONLINE_SOURCES_NVIDIA if nvidia else ())
    return {"disk": "30 to 40 GB" if nvidia else "about 20 GB", "time": "30 to 90 minutes",
            "sources": [{"what": what, "hosts": list(hosts)} for what, hosts in sources],
            "hosts": [h for _, hosts in sources for h in hosts]}


def online_text(gpu: str, dod: bool) -> str:
    needs = online_needs(gpu)
    names = "; ".join(f"{s['what']}: {', '.join(s['hosts'])}" for s in needs["sources"])
    return ("CIPHER's programs (its container images) are not on this machine yet. Its first start builds them from "
            f"the internet: several gigabytes of downloads ({needs['disk']} on disk), {needs['time']}. This server "
            f"needs HTTPS (port 443) access to {names}. "
            + ("With the egress allow-list on (Network), allow these names first. " if dod else "")
            + "Download servers can change names: if the first start stops at a download, its log names the server. "
              "The offline DOD install image carries CIPHER's images and needs none of this.")


def image_tag(version: str) -> str:
    """CIPHER's kit_image_tag."""
    tag = re.sub(r"[^A-Za-z0-9_.-]", "-", version or "")
    if not tag:
        return "dev"
    return (tag if re.match(r"[A-Za-z0-9_]", tag) else "v" + tag)[:128]


def image_prefix(folder: str) -> str:
    """CIPHER's kit_image_prefix (the compose project, from the folder name)."""
    name = re.sub(r"[^a-z0-9_.-]", "", Path(folder).name.lower())
    name = re.sub(r"[_.-]+", "-", name).strip("-")
    return name or "cipher"


def system_path(ctx, path) -> str:
    """A path under ctx.root as the installed system names it (the dry run's temporary root taken off)."""
    text, root = str(path), str(ctx.root).rstrip("/")
    return text[len(root):] if root and text.startswith(root + "/") else text


def project_name(folder: str) -> str:
    """docker compose's project name for the folder (CIPHER sets none)."""
    return re.sub(r"[^a-z0-9_-]", "", Path(folder).name.lower()) or "cipher"


class CipherProvider:
    """ctx.provider("cipher") while CIPHER is installed here (S3's agents, the Control Center).

    url(ctx)       https://cipher.<domain>
    mcp_url(ctx)   CIPHER's search tool for Quorate's agents (MCP over Streamable HTTP), or None. CIPHER 0.20.1 has
                   none (docs/decisions/integration.md); a CIPHER that offers one sets CIPHER_MCP_URL in its .env,
                   reachable from the AI router's containers."""

    def __init__(self, module: Cipher, view: Any) -> None:
        self.module = module
        self.view = view                    # the cipher module's own view (its folder is in its choices)

    def url(self, ctx: Any) -> str:
        return self.module.url(self.view)

    def mcp_url(self, ctx: Any) -> str | None:
        try:
            folder = self.module.installed_folder(self.view)
        except SetupError:
            return None
        value = kit.env_get(self.view.read_file(f"{folder}/.env") or "", "CIPHER_MCP_URL") or ""
        return value if re.match(r"^https?://[A-Za-z0-9.-]+(:\d+)?(/\S*)?$", value) else None


class Cipher(Module):
    id = "cipher"
    title = "CIPHER"
    summary = "Records the cameras of an interview room with live captions, transcripts and AI analysis, offline."
    group = "Apps"
    order = 65
    editions = ALL_EDITIONS
    requires = ("stacks", "gateway")
    optional = True
    default_enabled = False          # the schema turns it on for the DOD editions

    # -------------------------------------------------------------------------------------------- the form
    def schema(self, ctx):
        dod = ctx.is_dod
        fields = [
            info("CIPHER records the network cameras of an interview room, shows live captions and translation, and "
                 "lets analysts search, chat with and report on the transcripts. It runs on this server and needs no "
                 "internet once it is set up." + (" Quorate is not accredited for classified information: use CIPHER "
                                                  "for UNCLASSIFIED and CUI work only." if dod else ""),
                 key="about", icon="audio-lines"),
            field("kit_path", "text", "CIPHER kit", default="", placeholder=f"{kit.KIT_DIR}/CIPHER-<version>.zip",
                  pattern=r"/[^\s'\"$`]*", error="The CIPHER kit must be a full path, such as /run/media/usb/CIPHER.zip.",
                  pattern_message="A full path, such as /run/media/usb/CIPHER-0.20.1.zip.",
                  help="A CIPHER release zip or an unpacked CIPHER folder (on this server or a USB drive), used to "
                       "install CIPHER the first time. Empty: the kit that came with Quorate. Newer versions are "
                       "installed from Apps > CIPHER > Update.", monospace=True),
            field("live_video", "toggle", "Live video in the browser (WebRTC)", default=not dod,
                  help=f"The quickest live picture. The video reaches browsers on port {kit.WEBRTC_PORT} of this "
                       "server. Off: live video comes through the gateway (HTTPS), a few seconds later."),
        ]
        if dod:
            fields.append(warning("WebRTC video is encrypted by CIPHER's stream server, not by FIPS-validated "
                                  "cryptography: do not use it for CUI. Leave it off on networks that carry CUI.",
                                  key="live_video_warning", level="warning",
                                  when={"key": "live_video", "truthy": True}))
        fields += [
            field("gopro", "toggle", "Accept GoPro live streams (RTMP)", default=False,
                  help=f"A GoPro sends its stream to port {kit.GOPRO_PORT}. RTMP is not encrypted and a GoPro cannot "
                       "sign in, so only the addresses below may send."),
            field("gopro_cidrs", "list", "GoPro addresses allowed to send", item_type="cidr", default=[],
                  add_label="Add an address", when={"key": "gopro", "truthy": True},
                  help="The GoPro's address, such as 192.168.1.77/32. Empty: no GoPro may send."),
            field("ai", "select", "Where CIPHER's AI runs", default="quorate", options=[
                option("quorate", "Quorate's AI", icon="sparkles", badge="Recommended",
                       help="Transcripts, captions and chat use the AI engines Quorate set up for this machine "
                            "(Lemonade on AMD, with the NPU)."),
                option("own", "CIPHER's own engines", icon="cpu",
                       help="CIPHER runs its own models in its containers: on the NVIDIA GPU, or the processor.")]),
            field("gpu", "select", "Graphics for CIPHER's containers", default="auto", options=[
                option("auto", "The NVIDIA GPU when there is one"),
                option("cpu", "Processor only")],
                  help="AMD machines run CIPHER's AI in Lemonade on the host, whatever this says."),
            field("folder", "text", "CIPHER folder", default=kit.CIPHER_DIR, monospace=True,
                  pattern=r"/[A-Za-z0-9._/-]+", error="The CIPHER folder must be a full path (letters, digits, . _ - /).",
                  help="Advanced. Where CIPHER is kept: its recordings, database and settings live here."),
            field("setup_code", "secret_reveal", "CIPHER setup code", action="show_sign_in",
                  help="CIPHER's first visit asks for its administrator's name and password. This code proves it "
                       "is you. It works until the administrator is made."),
        ]
        if not self.images_ready(ctx):
            fields.insert(1, info(online_text(self.status_gpu(ctx), dod), key="online", icon="download"))
        return {"summary": self.summary, "group": "Apps", "icon": "audio-lines", "default_enabled": dod,
                "recommended": dod, "fields": fields}

    # -------------------------------------------------------------------------------------------- helpers
    @staticmethod
    def layer_cipher(ctx) -> dict:
        """On the DGX OS layer: the CIPHER that was there before Quorate (S6's /etc/quorate/layer.json "cipher")."""
        if ctx.base != "ubuntu-layer":
            return {}
        data = (ctx.read_json("/etc/quorate/layer.json", {}) or {}).get("cipher") or {}
        return data if isinstance(data, dict) and data.get("dir") else {}

    def folder(self, ctx, choices: dict | None = None) -> str:
        cfg = choices if choices is not None else ctx.config
        folder = os.path.normpath(str((cfg or {}).get("folder") or self.layer_cipher(ctx).get("dir")
                                      or kit.CIPHER_DIR))
        if not folder.startswith(FOLDER_PREFIXES) or folder.count("/") < 2:
            raise SetupError(f"The CIPHER folder must be under {', '.join(p.rstrip('/') for p in FOLDER_PREFIXES)}.")
        return folder

    def safe_folder(self, ctx) -> str:
        try:
            return self.folder(ctx)
        except SetupError:
            return kit.CIPHER_DIR

    def version(self, ctx, folder: str) -> str | None:
        return kit.read_version(ctx.read_file(f"{folder}/VERSION"))

    def state(self, ctx) -> dict:
        data = ctx.read_json(kit.STATE_FILE, {})
        return data if isinstance(data, dict) else {}

    def save_state(self, ctx, **changes: Any) -> dict:
        data = self.state(ctx)
        data.update(changes)
        ctx.mkdir(paths.STATE_DIR, 0o755)
        ctx.write_json(kit.STATE_FILE, data, mode=0o600)
        return data

    def packaged(self, ctx) -> kit.Kit | None:
        for path in kit.packaged_kits(ctx.path(kit.KIT_DIR)):
            try:
                return kit.Kit.open(path)
            except kit.KitError:
                continue
        return None

    def find_kit(self, ctx, path: str | None) -> kit.Kit | None:
        """The kit named, else the packaged one. A named kit that is not usable is an error."""
        if path:
            try:
                return kit.Kit.open(ctx.path(path))
            except kit.KitError as exc:
                raise SetupError(str(exc)) from exc
        return self.packaged(ctx)

    def update_running(self, ctx) -> bool:
        """An update holds the lock (Quorate's), or CIPHER's own update marker is there."""
        lock = ctx.path(kit.UPDATE_LOCK)
        if lock.exists():
            try:
                with open(lock, "a") as fh:
                    try:
                        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except OSError:
                        return True
                    fcntl.flock(fh, fcntl.LOCK_UN)
            except OSError:
                pass
        folder = self.safe_folder(ctx)
        return ctx.exists(f"{folder}/.cipher-updating")

    def url(self, ctx) -> str:
        return f"https://{ctx.fqdn(kit.ROUTE)}"

    def ai_info(self, ctx) -> dict | None:
        """What Quorate's AI module (S3) says CIPHER may use: provider.endpoint(ctx) -> {"engine", "url",
        "lemonade_url", "api_key_secret"}. None without one."""
        provider = ctx.provider("ai")
        if provider is None:
            return None
        for name in ("cipher_endpoint", "endpoint"):
            fn = getattr(provider, name, None)
            if callable(fn):
                try:
                    data = fn(ctx)
                except Exception:  # noqa: BLE001 - another module's problem must not stop CIPHER
                    return None
                return data if isinstance(data, dict) else None
        return None

    def images_ready(self, ctx) -> bool:
        """CIPHER's images are on this machine: built or loaded before, or all on the offline install image."""
        if self.state(ctx).get("built_gpu"):
            return True
        folder = self.safe_folder(ctx)
        version = self.version(ctx, folder) if kit.is_installed(ctx.path(folder)) else None
        if not version:
            packaged = self.packaged(ctx)
            version = packaged.version if packaged else None
        refs = self.offline_refs(ctx, folder, version) if version else []
        return bool(refs) and len(images_on_disk(refs, ctx.path(paths.IMAGES_DIR))) == len(refs)

    def status_gpu(self, ctx) -> str:
        """What CIPHER's images would be made for here (without asking Docker): nvidia or cpu."""
        built = self.state(ctx).get("built_gpu")
        if built in ("cpu", "nvidia"):
            return built
        profile = (ctx.hardware or {}).get("profile", "cpu")
        want = ctx.config.get("gpu", "auto") if ctx.module_id else "auto"
        return "nvidia" if profile in ("nvidia", "nvidia-gb10") and want != "cpu" else "cpu"

    def check_online(self, ctx, gpu: str) -> None:
        """Before a first start that builds CIPHER's images: say what happens and what it needs, and stop early (with
        the names) when the internet is not reachable, instead of failing deep inside CIPHER's build."""
        needs = online_needs(gpu)
        ctx.say(f"CIPHER's images are not on this machine: its first start builds them from the internet "
                f"({needs['disk']} on disk, {needs['time']})")
        for src in needs["sources"]:
            ctx.detail(f"needs HTTPS to {', '.join(src['hosts'])} ({src['what']})")
        unreachable = [host for host in ONLINE_PROBES
                       if ctx.run(["curl", "-sS", "-o", "/dev/null", "--max-time", "15", f"https://{host}/"],
                                  check=False, timeout=30).returncode != 0]
        if unreachable:
            raise SetupError("CIPHER's first start builds its images from the internet, and this server cannot reach "
                             f"{', '.join(unreachable)}. Connect it to the internet"
                             + (" (with the egress allow-list on, allow the names listed above in Network)"
                                if ctx.is_dod else "")
                             + ", then apply CIPHER again. CIPHER is installed and keeps its settings; nothing was "
                               "started. The offline DOD install image carries CIPHER's images and needs no internet.")

    def gpu(self, ctx, want: str) -> str:
        profile = (ctx.hardware or {}).get("profile", "cpu")
        if profile not in ("nvidia", "nvidia-gb10") or want == "cpu":
            return "cpu"
        runtimes = ctx.run(["docker", "info", "--format", "{{json .Runtimes}}"], check=False, timeout=30).stdout
        return kit.gpu_mode(profile, want, kit.nvidia_usable(ctx.exists, runtimes or ""))

    # -------------------------------------------------------------------------------------------- running CIPHER
    def run_cipher(self, ctx, folder: str, args: list[str], *, log: str | None = None) -> int:
        """CIPHER's start script with these arguments, in its folder; every output line redacted, then shown (and
        written to `log` when given). Nobody can answer questions: CIPHER then takes its unattended answers."""
        root = ctx.path(folder)
        env_path = f"{folder}/.env"
        redact = kit.Redactor(kit.known_secrets(ctx.read_file(env_path) or ""))
        log_path = ctx.path(log) if log else None

        def on_line(line: str) -> None:
            if "generated" in line or "setup code" in line.lower():
                redact.add(*kit.known_secrets(ctx.read_file(env_path) or ""))
            safe = redact(line)
            if safe.startswith("==> "):            # CIPHER's own steps show as steps
                safe = "» " + safe[4:]
                ctx.say(safe)
            else:
                ctx.detail(safe)
            if log_path is not None:
                kit.append_log(log_path, safe)

        env = dict(os.environ)
        env.update({"CIPHER_HEALTH_WAIT_SECONDS": "900", "TERM": "dumb"})
        address = lan(ctx).get("address")
        if address:
            env["CIPHER_WEBRTC_HOSTS"] = address
        return ctx.runner.stream(["bash", str(root / kit.START_SCRIPT), *args], on_line, env=env, cwd=str(root))

    def admin_needed(self, ctx) -> bool | None:
        """Has CIPHER no account yet? (api.cli first-admin-needed: 0 yes, 3 no) None: CIPHER did not say."""
        proc = ctx.run(["docker", "exec", "cipher-api", "python3", "-m", "api.cli", "first-admin-needed"],
                       check=False, timeout=60)
        return {0: True, 3: False}.get(proc.returncode)

    def containers(self, ctx) -> dict[str, str]:
        fmt = "{{.Name}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}"
        proc = ctx.run(["docker", "inspect", "--format", fmt, *kit.CONTAINERS], check=False, timeout=30)
        out = {name: "missing" for name in kit.CONTAINERS}
        for line in (proc.stdout or "").splitlines():
            parts = line.strip().lstrip("/").split("|")
            if len(parts) >= 2 and parts[0] in out:
                out[parts[0]] = parts[1] + (f" {parts[2]}" if len(parts) > 2 and parts[2] else "")
        return out

    # -------------------------------------------------------------------------------------------- apply
    def apply(self, ctx, choices):
        folder = self.folder(ctx, choices)
        existing = self.layer_cipher(ctx)
        if existing and not existing.get("adopted"):
            # the layer keeps the machine's CIPHER on its own ports (--keep-cipher-port, or its move rolled back)
            raise SetupError(f"This DGX OS machine's CIPHER ({existing['dir']}) stays on its own ports for now. To "
                             "manage it here, let the layer move it behind the gateway: sudo quorate-layer install "
                             "(without --keep-cipher-port). Quorate does not install a second CIPHER.")
        root = ctx.path(folder)
        ctx.systemctl("enable", "--now", "docker")
        state = self.state(ctx)
        installed = kit.is_installed(root)
        if not installed:
            found = self.find_kit(ctx, choices.get("kit_path"))
            if found is None:
                ctx.warn("CIPHER: there is no CIPHER kit on this machine yet. Give Quorate one (a CIPHER zip, for "
                         "example on a USB drive) in Apps > CIPHER, and it is set up from there.")
                ctx.config.update(installed=False)
                return
            if root.exists() and any(root.iterdir()):
                raise SetupError(f"{folder} holds other files, so CIPHER is not put there. Choose an empty folder "
                                 "(Advanced) or move those files away.")
            ctx.say(f"Installing CIPHER {found.version} in {folder}")
            try:
                count = found.install(root)
            except (kit.KitError, OSError) as exc:
                raise SetupError(f"CIPHER could not be copied into {folder}: {exc}") from exc
            ctx.detail(f"{count} files from {found.path.name}")
        version = self.version(ctx, folder)
        if not version:
            raise SetupError(f"{folder}/VERSION holds no CIPHER version.")
        packaged = self.packaged(ctx)
        if packaged and kit.newer(packaged.version, version):
            ctx.say(f"CIPHER {packaged.version} is ready to install (this server runs {version}): update it from "
                    "Apps > CIPHER when nothing is being recorded")
        updating = self.update_running(ctx)

        want_gpu = self.gpu(ctx, choices.get("gpu", "auto"))
        ai = self.ai_info(ctx) if choices.get("ai", "quorate") == "quorate" else None
        lemonade = kit.lemonade_url(ai)
        if choices.get("ai", "quorate") == "quorate" and not lemonade:
            ctx.detail("Quorate's AI does not offer CIPHER an engine here yet: CIPHER uses its own")
        built = state.get("built_gpu")
        use_gpu = want_gpu
        rebuild = bool(built) and built != want_gpu and state.get("rebuild_failed_for") != want_gpu
        if built and built != want_gpu and not rebuild:
            use_gpu = built
        self.write_env(ctx, folder, choices, use_gpu, lemonade, ai, state)
        self.write_user_compose(ctx, folder, bool(choices.get("live_video")),
                                ai_network=bool(lemonade and "//ai-" in lemonade))
        self.remove_cron(ctx, folder)
        allowlist = ctx.provider("allowlist")            # DOD: fapolicyd lets bash/sh/python run CIPHER's scripts
        if allowlist is not None and hasattr(allowlist, "allow_folder"):
            allowlist.allow_folder(ctx, "cipher", [f"{folder}/scripts"])
        offline = self.load_offline_images(ctx, folder, version, state)
        if offline.get("built_gpu") and not built:
            built = offline["built_gpu"]
            rebuild = built != want_gpu
            if rebuild:
                self.write_env(ctx, folder, choices, want_gpu, lemonade, ai, state)

        ctx.gateway.add_route(kit.ROUTE, kit.UPSTREAM, title="CIPHER", websocket=True, max_body="0", timeout=3600)
        for port, on in ((f"{kit.WEBRTC_PORT}/udp", choices.get("live_video")),
                         (f"{kit.WEBRTC_PORT}/tcp", choices.get("live_video")),
                         (f"{kit.GOPRO_PORT}/tcp", choices.get("gopro"))):
            (ctx.firewall.allow if on else ctx.firewall.remove)(port)
        ctx.config.update(installed=True, version=version, gpu_mode=use_gpu, ai_mode="quorate" if lemonade else "own")

        if updating:
            ctx.warn("CIPHER is being updated right now: its settings are saved and take effect when the update ends.")
            return
        if rebuild:
            ctx.say(f"Making CIPHER's images again for {'the NVIDIA GPU' if want_gpu == 'nvidia' else 'the processor'} "
                    "(this needs the internet and can take a long time)")
            rc = self.run_cipher(ctx, folder, ["--build"])
            if rc == 0:
                self.save_state(ctx, built_gpu=want_gpu, rebuild_failed_for=None)
                use_gpu = want_gpu
            else:
                ctx.warn(f"CIPHER's images could not be made for the new setting (exit {rc}); it keeps running as "
                         "before. Connect the server to the internet, then Apps > CIPHER > Make the images again.")
                self.save_state(ctx, rebuild_failed_for=want_gpu)
                use_gpu = built
                self.write_env(ctx, folder, choices, use_gpu, lemonade, ai, self.state(ctx))
                rc = self.run_cipher(ctx, folder, ["start"])
        else:
            first = not (offline.get("ready") or state.get("built_gpu"))
            if first:
                self.check_online(ctx, use_gpu)
            ctx.say(f"Starting CIPHER {version}" + (" (the first time it builds its images: this can take an hour)"
                                                    if first else ""))
            rc = self.run_cipher(ctx, folder, ["start"])
        if rc != 0:
            raise SetupError(f"CIPHER did not start (exit {rc}). What it said is above; its own logs are in "
                             f"{folder}/logs. Nothing of its data was changed.")
        if not self.state(ctx).get("built_gpu"):
            self.save_state(ctx, built_gpu=use_gpu)
        ctx.config.update(gpu_mode=use_gpu)
        needed = self.admin_needed(ctx)
        self.save_state(ctx, admin_needed=needed, version=version)
        ctx.say(f"CIPHER: {self.url(ctx)}")
        if needed:
            ctx.say("CIPHER asks for its administrator at the first visit: the setup code is in Apps > CIPHER "
                    "(Show the setup code)")

    def write_env(self, ctx, folder: str, choices: dict, gpu: str, lemonade: str | None, ai: dict | None,
                  state: dict) -> None:
        """CIPHER's .env with Quorate's settings (made from .env.example the first time, as CIPHER does; its own
        secrets are made by CIPHER's gen-secrets.sh at the start). Everything else in it is left as it is."""
        path = f"{folder}/.env"
        text = ctx.read_file(path)
        if text is None:
            text = (ctx.read_file(f"{folder}/.env.example") or "").replace("\r", "")
        gopro = bool(choices.get("gopro"))
        cidrs = [str(c) for c in (choices.get("gopro_cidrs") or []) if c]
        values = {"CIPHER_HTTP_PORT": kit.HTTP_BIND, "CIPHER_TLS": "0", "CIPHER_ADMIN_SETUP": "browser",
                  "CIPHER_SELF_REPAIR_CRON": "0", "CIPHER_AI_SETUP": "no", "CIPHER_GPU": gpu,
                  "MEDIAMTX_WEBRTC_ENABLED": "1" if choices.get("live_video") else "0",
                  "GOPRO_RTMP_BIND": "0.0.0.0" if gopro else "127.0.0.1",
                  "GOPRO_RTMP_ALLOWED_CIDRS": ",".join(cidrs) if gopro else ""}
        if gpu == "nvidia":
            # A second vLLM next to Quorate's would take the same GPU memory: CIPHER's chat then uses Ollama.
            values["CIPHER_CHAT_ENGINE"] = "ollama" if ai else "auto"
        managed = state.get("managed_lemonade")
        if lemonade:
            values["LEMONADE_URL"] = lemonade
            secret = (ai or {}).get("api_key_secret")
            key = ctx.secrets.get(secret) if isinstance(secret, str) and secret else None
            if key and kit.ENV_VALUE.match(key):
                values["LEMONADE_API_KEY"] = key
        elif managed and kit.env_get(text, "LEMONADE_URL") == managed:
            values["LEMONADE_URL"] = ""                      # Quorate set it before: take it back
        try:
            new = kit.env_apply(text, values)
        except ValueError as exc:
            raise SetupError(f"CIPHER's settings: {exc}") from exc
        if new != text or not ctx.exists(path):
            ctx.write_file(path, new, 0o600, backup=False)
        if lemonade != managed:
            self.save_state(ctx, managed_lemonade=lemonade)

    def write_user_compose(self, ctx, folder: str, live_video: bool, ai_network: bool = False) -> None:
        path = f"{folder}/{kit.USER_COMPOSE}"
        current = ctx.read_file(path)
        if current is not None and not kit.is_quorate_file(current):
            ctx.warn(f"CIPHER: {path} is your own, so Quorate left it alone. Without Quorate's additions Quorate Heal "
                     f"may restart CIPHER's containers too, and live video stays on port {kit.WEBRTC_PORT}.")
            return
        services = kit.compose_services(ctx.read_file(f"{folder}/docker-compose.yml") or "")
        text = kit.user_compose(services, live_video=live_video, ai_network=ai_network)
        if text != current:
            ctx.write_file(path, text, 0o644, backup=False)

    def remove_cron(self, ctx, folder: str) -> None:
        """CIPHER's own start adds a cron entry for its self-repair check; Quorate Heal runs that check instead."""
        if ctx.which("crontab") is None:
            return
        listing = ctx.run(["crontab", "-l"], check=False, timeout=20).stdout or ""
        if f"# cipher-self-repair {ctx.path(folder)}" in listing:
            ctx.run(["python3", str(ctx.path(folder) / "scripts/cipher_heal.py"), "--root", str(ctx.path(folder)),
                     "uninstall"], check=False, timeout=60)
            ctx.detail("CIPHER's self-repair check now runs with Quorate Heal (its cron entry is gone)")

    def offline_refs(self, ctx, folder: str, version: str) -> list[str]:
        """The images of src/stacks/cipher that belong to this CIPHER version and folder (empty: none)."""
        stack = ctx.stacks.known().get("cipher")
        if stack is None:
            return []
        refs = stack.images()
        prefix, tag = image_prefix(folder), image_tag(version)
        mine = [r for r in refs if r.startswith("cipher-")]
        if not mine or not all(r.startswith(prefix + "-") and r.endswith(":" + tag) for r in mine):
            return []
        return refs

    def load_offline_images(self, ctx, folder: str, version: str, state: dict) -> dict:
        """CIPHER's images from the offline install image (build/cipher-images.sh made them): loaded, and when all
        of CIPHER's own images are there, CIPHER is told they match its version, so its start builds nothing (no
        internet needed). The Whisper models of the pack go into CIPHER's model cache once."""
        refs = self.offline_refs(ctx, folder, version)
        if not refs:
            return {}
        waiting = images_on_disk(refs, ctx.path(paths.IMAGES_DIR))
        if waiting:
            ctx.say(f"Loading CIPHER's images from the install image ({len(waiting)})")
            ctx.stream([f"{paths.LIBEXEC}/quorate-images", "load", *waiting])
        have = {r for r in refs if ctx.run(["docker", "image", "inspect", "--format", "{{.Id}}", r],
                                           check=False, timeout=30).returncode == 0}
        built = [r for r in refs if r.startswith("cipher-") and "-models:" not in r]
        out: dict = {}
        if built and set(built) <= have:
            out["ready"] = True
            marker = f"{folder}/.cipher-built-version"
            if kit.read_version(ctx.read_file(marker)) != version:
                ctx.write_file(marker, version + "\n", 0o644, backup=False)
                ctx.detail(f"CIPHER {version}'s images came with the install image: nothing to build")
        models = next((r for r in refs if "-models:" in r and r in have), None)
        if models:
            label = ctx.run(["docker", "image", "inspect", "--format",
                             '{{ index .Config.Labels "com.quorate.cipher.variant" }}', models],
                            check=False, timeout=30).stdout.strip()
            if out.get("ready") and label in ("cpu", "nvidia"):
                out["built_gpu"] = label
            if state.get("models_seeded") != version:
                gpu = kit.env_get(ctx.read_file(f"{folder}/.env") or "", "CIPHER_GPU") or "cpu"
                target = (str(ctx.path(folder) / "cipher-hf-cache") if gpu == "nvidia"
                          else f"{project_name(folder)}_cipher-hf-cache")
                rc = ctx.run(["docker", "run", "--rm", "--network", "none", "-v", f"{target}:/opt/hf-cache",
                              "--entrypoint", "sh", models, "-c", "cp -a -n /models/hf-cache/. /opt/hf-cache/"],
                             check=False, timeout=1800).returncode
                if rc == 0:
                    self.save_state(ctx, models_seeded=version)
                    ctx.detail("CIPHER's speech models came with the install image")
        if out.get("built_gpu") and not state.get("built_gpu"):
            self.save_state(ctx, built_gpu=out["built_gpu"])
        return out

    def disable(self, ctx):
        folder = self.safe_folder(ctx)
        if kit.is_installed(ctx.path(folder)):
            ctx.say("Stopping CIPHER (its recordings, accounts and settings stay)")
            self.run_cipher(ctx, folder, ["down"])
        for port in (f"{kit.WEBRTC_PORT}/udp", f"{kit.WEBRTC_PORT}/tcp", f"{kit.GOPRO_PORT}/tcp"):
            ctx.firewall.remove(port)

    # -------------------------------------------------------------------------------------------- status, health
    def status(self, ctx):
        folder = self.safe_folder(ctx)
        installed = kit.is_installed(ctx.path(folder))
        version = self.version(ctx, folder) if installed else None
        packaged = self.packaged(ctx)
        state = self.state(ctx)
        upd = dict(state.get("update") or {})
        upd["running"] = self.update_running(ctx)
        out = {"installed": installed, "folder": folder, "version": version,
               "kit_version": packaged.version if packaged else None,
               "kit_path": system_path(ctx, packaged.path) if packaged else None,
               "update_available": bool(installed and packaged and kit.newer(packaged.version, version)),
               "gpu": state.get("built_gpu"), "admin_needed": state.get("admin_needed"),
               "ai": "quorate" if state.get("managed_lemonade") else "own",
               "update": upd, "capture_accounts": list(state.get("capture_accounts") or []),
               "url": self.url(ctx) if installed else None,
               "live_video": bool(ctx.config.get("live_video")) if ctx.module_id else None}
        ready = self.images_ready(ctx)
        out["images"] = {"ready": ready, "online": None if ready else online_needs(self.status_gpu(ctx))}
        if installed:
            out["links"] = [{"name": "CIPHER", "url": self.url(ctx), "icon": "cipher",
                             "about": "Interview recording, live captions and transcript analysis"}]
        return out

    def health(self, ctx):
        folder = self.safe_folder(ctx)
        if not kit.is_installed(ctx.path(folder)):
            return {"ok": False, "detail": "CIPHER is not installed yet: it waits for a CIPHER kit.",
                    "services": [{"name": "CIPHER", "ok": False, "detail": "not installed", "restart": False}],
                    "public": {"installed": False}}
        version = self.version(ctx, folder)
        public = {"installed": True, "version": version, "url": self.url(ctx),
                  "admin_needed": self.state(ctx).get("admin_needed")}
        if self.update_running(ctx):
            public["state"] = "updating"
            return {"ok": True, "detail": "being updated", "public": public,
                    "services": [{"name": "CIPHER", "ok": True, "detail": "being updated", "restart": False}]}
        states = self.containers(ctx)
        down = [n for n in kit.MUST_BE_UP if not states[n].startswith("running") or "unhealthy" in states[n]
                or "starting" in states[n]]
        answers = ctx.run(["curl", "--noproxy", "*", "-fsS", "-o", "/dev/null", "--max-time", "5",
                           f"{kit.UPSTREAM}/api/health"], check=False, timeout=15).returncode == 0
        repairs = self.self_repair(ctx, folder)
        ok = not down and answers
        detail = "" if ok else ("not running: " + ", ".join(down) if down else "does not answer on its web address")
        if repairs:
            detail = (detail + "; " if detail else "") + "CIPHER's self-repair: " + "; ".join(repairs[-3:])
        public["state"] = "running" if ok else "problem"
        return {"ok": ok, "detail": detail, "public": public,
                "services": [{"name": "CIPHER", "ok": ok, "detail": detail or "running", "restart": False}]}

    def self_repair(self, ctx, folder: str) -> list[str]:
        """CIPHER's own host-side self-repair check (what its cron entry ran every 2 minutes), only while an
        administrator has it switched on in CIPHER (System > Self-repair). It alone restarts CIPHER's containers."""
        flags = ctx.read_json(f"{folder}/ai-state/self-repair.json", {})
        if not (isinstance(flags, dict) and flags.get("enabled") and flags.get("services")):
            return []
        lines: list[str] = []
        redact = kit.Redactor()
        ctx.runner.stream(["bash", str(ctx.path(folder) / kit.START_SCRIPT), "heal", "--quiet"],
                          lambda line: lines.append(redact(line)), cwd=str(ctx.path(folder)))
        return [line for line in lines if line.startswith("[")]

    def maintain(self, ctx):
        folder = self.safe_folder(ctx)
        if not kit.is_installed(ctx.path(folder)):
            return
        needed = self.admin_needed(ctx)
        if needed is not None and needed != self.state(ctx).get("admin_needed"):
            self.save_state(ctx, admin_needed=needed)

    # -------------------------------------------------------------------------------------------- actions
    def actions(self):
        return {"status": self.act_status, "show_sign_in": self.show_sign_in, "update": self.update,
                "update_status": self.update_status, "update_run": self.update_run, "retry_build": self.retry_build,
                "add_capture_account": self.add_capture_account, "list_capture_accounts": self.list_capture_accounts,
                "remove_capture_account": self.remove_capture_account}

    def providers(self, ctx):
        try:
            self.installed_folder(ctx)
        except (SetupError, ValueError, OSError):
            return {}
        return {"cipher": CipherProvider(self, ctx)}

    def installed_folder(self, ctx) -> str:
        folder = self.safe_folder(ctx)
        if not kit.is_installed(ctx.path(folder)):
            raise SetupError("CIPHER is not installed yet: switch it on in Setup (Apps > CIPHER) first.")
        return folder

    def act_status(self, ctx, payload):
        values = self.status(ctx)
        if values["installed"]:
            values["containers"] = self.containers(ctx)
            needed = self.admin_needed(ctx)
            if needed is not None:
                values["admin_needed"] = needed
        return {"values": {"cipher": values}}

    def show_sign_in(self, ctx, payload):
        """The setup code while CIPHER has no administrator (shown once in the Control Center; never in status or
        a log), else where to sign in."""
        folder = self.installed_folder(ctx)
        url = self.url(ctx)
        needed = self.admin_needed(ctx)
        if needed is not None:
            self.save_state(ctx, admin_needed=needed)
        if needed is False:
            return {"message": "CIPHER's administrator is made: sign in with the name and password chosen there. "
                               "Other people get their accounts from that administrator, in CIPHER > Accounts.",
                    "url": url, "url_label": "Open CIPHER", "values": {"admin_needed": False}}
        code = kit.env_get(ctx.read_file(f"{folder}/.env") or "", "CIPHER_SETUP_CODE")
        if not code:
            return {"ok": False, "message": "This CIPHER has no setup code (its administrator was made at its own "
                                            "terminal). A forgotten password: Apps > CIPHER > Reset password."}
        return {"message": "Open CIPHER: its first visit asks for the administrator's name and a password of 12 or "
                           "more characters, with this code. It works until the administrator is made.",
                "secret": code, "secret_label": "CIPHER setup code", "url": url, "url_label": "Open CIPHER",
                "values": {"admin_needed": needed}}

    # ---- updates
    def update_info(self, ctx, offset: int = 0) -> dict:
        upd = dict(self.state(ctx).get("update") or {})
        upd["running"] = self.update_running(ctx)
        lines, nxt = kit.read_log(ctx.path(kit.UPDATE_LOG), offset)
        upd.update(lines=lines, next=nxt)
        return upd

    def update(self, ctx, payload):
        """Start CIPHER's own update in the background (systemd-run): {kit_path, when_idle}. It survives the browser
        being closed; update_status shows its output."""
        folder = self.installed_folder(ctx)
        if self.update_running(ctx):
            return {"ok": False, "message": "An update of CIPHER is already running.",
                    "values": {"update": self.update_info(ctx)}}
        path = str(payload.get("kit_path") or "").strip()
        if path and not path.startswith("/"):
            raise SetupError("The CIPHER kit must be a full path, such as /run/media/usb/CIPHER-0.20.1.zip.")
        found = self.find_kit(ctx, path or None)
        if found is None:
            raise SetupError("There is no CIPHER kit to update from: name a CIPHER zip file or folder.")
        current = self.version(ctx, folder)
        if not kit.newer(found.version, current) and not payload.get("force"):
            return {"ok": False, "message": f"CIPHER {current} is installed and the kit is {found.version}: there is "
                                            "nothing newer to install."}
        kit_path = path or system_path(ctx, found.path)
        request = {"kit_path": kit_path, "when_idle": bool(payload.get("when_idle")), "force": bool(payload.get("force")),
                   "from": current, "to": found.version, "asked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "user": ctx.user}
        ctx.mkdir(paths.STATE_DIR, 0o755)
        ctx.write_json(kit.UPDATE_REQUEST, request, mode=0o600)
        ctx.mkdir(paths.LOG_DIR, 0o750)
        ctx.write_file(kit.UPDATE_LOG, "", 0o600, backup=False)
        self.save_state(ctx, update={"state": "starting", "from": current, "to": found.version,
                                     "when_idle": request["when_idle"], "asked_at": request["asked_at"]})
        proc = ctx.run(["systemd-run", f"--unit={kit.UPDATE_UNIT}", "--collect", "--quiet",
                        "--description=CIPHER update (Quorate)", f"{paths.LIBEXEC}/quorate-setup", "action", "cipher",
                        "update_run"], check=False, timeout=60)
        if proc.returncode != 0:
            self.save_state(ctx, update={"state": "failed", "from": current, "to": found.version,
                                         "error": "could not start"})
            raise SetupError("The update could not be started: " + ((proc.stderr or proc.stdout or "").strip()
                                                                    .splitlines() or ["systemd-run failed"])[-1])
        when = " It waits until nothing is recorded and no AI job runs." if request["when_idle"] else ""
        return {"message": f"Updating CIPHER {current} to {found.version}.{when} Every recording, account and setting "
                           "is kept, and the old version comes back by itself if the new one does not start.",
                "values": {"update": self.update_info(ctx)}}

    def retry_build(self, ctx, payload):
        """After images could not be made for a new GPU setting (no internet): try again at the next Apply."""
        self.installed_folder(ctx)
        self.save_state(ctx, rebuild_failed_for=None)
        return {"message": "CIPHER's images are made again at the next Apply of CIPHER (it needs the internet)."}

    def update_status(self, ctx, payload):
        return {"values": {"update": self.update_info(ctx, int(payload.get("offset") or 0))}}

    def update_run(self, ctx, payload):
        """The update itself (systemd-run starts it): CIPHER's `update <kit> --yes [--when-idle]`, its output
        redacted into the update log."""
        folder = self.installed_folder(ctx)
        request = ctx.read_json(kit.UPDATE_REQUEST, {})
        if not isinstance(request, dict) or not request.get("kit_path"):
            raise SetupError("There is no update request.")
        lock_path = ctx.path(kit.UPDATE_LOCK)
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return {"ok": False, "message": "An update of CIPHER is already running."}
            started = time.strftime("%Y-%m-%d %H:%M:%S")
            upd = {"state": "running", "from": request.get("from"), "to": request.get("to"), "started_at": started,
                   "when_idle": bool(request.get("when_idle"))}
            self.save_state(ctx, update=upd)
            log = kit.UPDATE_LOG
            kit.append_log(ctx.path(log), f"» Updating CIPHER {request.get('from')} to {request.get('to')}")
            self.load_offline_images(ctx, folder, str(request.get("to")), self.state(ctx))
            args = ["update", str(ctx.path(request["kit_path"])), "--yes"]
            if request.get("when_idle"):
                args.append("--when-idle")
            if request.get("force"):
                args.append("--force")
            rc = self.run_cipher(ctx, folder, args, log=log)
            after = self.version(ctx, folder)
            done = rc == 0 and after == request.get("to")
            kit.append_log(ctx.path(log), ("» CIPHER " + str(after) + " is running") if done else
                           f"! The update did not finish (exit {rc}); CIPHER {after} is running")
            upd.update(state="done" if done else "failed", rc=rc, finished_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                       version=after)
            changes: dict = {"update": upd, "version": after}
            if done:
                changes["built_gpu"] = kit.env_get(ctx.read_file(f"{folder}/.env") or "", "CIPHER_GPU") or "cpu"
            self.save_state(ctx, **changes)
            fcntl.flock(lock, fcntl.LOCK_UN)
        ctx.remove(kit.UPDATE_REQUEST)
        return {"ok": done, "message": f"CIPHER {after} is running." if done else
                f"The update did not finish; CIPHER {after} is running (its log: {kit.UPDATE_LOG})."}

    # ---- capture-station accounts (blueprint 3.9a)
    def cipher_python(self, ctx, script: str) -> dict:
        states = self.containers(ctx)
        if not states["cipher-api"].startswith("running"):
            raise SetupError("CIPHER is not running, so its accounts cannot be changed now. Start it (Apply) first.")
        proc = ctx.run(["docker", "exec", "-i", "cipher-api", "python3", "-"], input=script, check=False, timeout=120)
        return kit.capture_result(proc.stdout)

    def add_capture_account(self, ctx, payload):
        """A CIPHER account for a capture station, with the least role that may record (operator). The password is
        made inside CIPHER and comes back once, in `secret`."""
        self.installed_folder(ctx)
        name = str(payload.get("name") or "").strip()
        try:
            username = kit.capture_username(name)
        except ValueError as exc:
            raise SetupError(str(exc)) from exc
        res = self.cipher_python(ctx, kit.capture_script("add", username))
        if res.get("code") == "exists":
            raise SetupError(f"CIPHER already has an account called {username}. Choose another name, or reset that "
                             "account's password in CIPHER > Accounts.")
        if not res.get("ok") or not res.get("password"):
            raise SetupError(f"CIPHER could not make the account: {res.get('error') or 'no answer'}")
        accounts = [a for a in self.state(ctx).get("capture_accounts") or [] if a.get("username") != username]
        account = {"username": username, "name": name, "role": res.get("role", kit.LEAST_ROLE),
                   "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        self.save_state(ctx, capture_accounts=accounts + [account])
        return {"message": f"CIPHER account {username} is made for {name} with the role operator (CIPHER's least "
                           "role that may start and stop recordings). Type this password on the station once.",
                "secret": res["password"], "secret_label": f"Password for {username}",
                "values": {"account": account}}

    def list_capture_accounts(self, ctx, payload):
        return {"values": {"accounts": list(self.state(ctx).get("capture_accounts") or [])}}

    def remove_capture_account(self, ctx, payload):
        """Switch off a capture-station account Quorate made (it is signed out everywhere; its recordings stay)."""
        self.installed_folder(ctx)
        raw = str(payload.get("username") or payload.get("name") or "").strip()
        try:
            username = raw if raw.startswith(kit.CAPTURE_PREFIX) else kit.capture_username(raw)
        except ValueError as exc:
            raise SetupError(str(exc)) from exc
        accounts = self.state(ctx).get("capture_accounts") or []
        if not any(a.get("username") == username for a in accounts):
            raise SetupError(f"{username} is not a capture-station account made by Quorate.")
        res = self.cipher_python(ctx, kit.capture_script("remove", username))
        if not res.get("ok"):
            raise SetupError(f"CIPHER could not switch the account off: {res.get('error') or 'no answer'}")
        self.save_state(ctx, capture_accounts=[a for a in accounts if a.get("username") != username])
        return {"message": f"CIPHER account {username} is switched off and signed out everywhere."}


if __name__ == "__main__":  # pragma: no cover - for people: python3 -m quorate.modules.cipher
    print(json.dumps({"module": Cipher.id, "folder": kit.CIPHER_DIR}))
