"""App stacks (blueprint 3.5): src/stacks/<id>/compose.yaml + stack.json, installed to /srv/stacks/<id>/.

    ctx.stacks.all()                          {id: Stack} for this edition and arch
    ctx.stacks.install("games", settings={"rom_library": "/mnt/media/roms"}, env={"EXTRA": "1"})
    ctx.stacks.up("games") / ctx.stacks.down("games")      exit code of docker compose (output streamed)
    ctx.stacks.states()                       {id: {"made", "containers", "running", "unhealthy"}}

install() copies the compose file the first time (never over the person's edits; only the #gpu / #dri marker lines
are switched on later), writes compose.override.yaml (joins the shared Docker network "quorate"), and writes .env
(0600): the existing values, then PUID/PGID/TZ/QUORATE_BIND/QUORATE_DOMAIN, stack.json "env" defaults, its
"secrets" (an existing value is kept and copied to ctx.secrets, else ctx.secrets makes one), its "settings", the
OIDC values of its services and finally the caller's env. It also registers the services' gateway routes and OIDC
clients, and makes the /srv/appdata folders the compose file binds (owned by PUID:PGID).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from quorate import paths, schema as sch
from quorate.errors import SetupError

ENV_SAFE = re.compile(r"^[A-Za-z0-9!%*+,./:;=?@^_~-]*$")      # written as it is
ENV_OK = re.compile(r"^[^'\n\r\x00]*$")                          # anything else is written in single quotes
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
STACK_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MEDIA_GID = 13000
NETWORK = "quorate"
OVERRIDE = ("# Made by Quorate Setup: this stack joins the shared Docker network \"quorate\" (the gateway, single\n"
            "# sign-on and the other stacks reach it there). Written again on every Apply; edit compose.yaml instead.\n"
            "networks:\n  default:\n    name: quorate\n    external: true\n")
GPU_VALUES = ("none", "optional", "required")
IMAGE_LINE = re.compile(r"^\s*image:\s*[\"']?([^\s\"'#]+)", re.M)


# -------------------------------------------------------------------------------------------------- the files
class Stack:
    """One stack.json (with its folder)."""

    def __init__(self, data: dict, folder: Path) -> None:
        self.folder = Path(folder)
        self.data = data
        self.id: str = data["id"]
        self.title: str = data.get("title") or self.id
        self.about: str = data.get("about", "")
        self.group: str = data.get("group", "Apps")
        self.editions: list[str] = list(data.get("editions") or [])
        self.default_on = data.get("default", False)          # true / false / a list of editions
        self.required: bool = bool(data.get("required", False))
        self.arch: list[str] = list(data.get("arch") or ["x86_64", "aarch64"])
        self.gpu: str = data.get("gpu", "none")
        self.order: int = int(data.get("order", 50))
        self.offline: bool = bool(data.get("offline", True))
        self.network: bool = bool(data.get("network", True))
        self.module: str = data.get("module", "stacks")
        self.dns: bool = bool(data.get("dns", False))
        self.secrets: dict = dict(data.get("secrets") or {})
        self.env: dict = {k: str(v) for k, v in (data.get("env") or {}).items()}
        self.settings: list[dict] = list(data.get("settings") or [])
        self.folders: list = list(data.get("folders") or [])
        self.firewall: list = list(data.get("firewall") or [])
        self.services: list[dict] = list(data.get("services") or [])
        # optional parts (compose profiles): {name: {"title", "help", "editions": [where they are on by default]}};
        # a service of a part that is off is not routed, linked or opened (R1-013: DOD leaves the Docker-socket and
        # file tools off)
        self.profiles: dict = dict(data.get("profiles") or {})

    def profile_key(self, name: str) -> str:
        return f"{self.id}.profile.{name}"

    def profiles_on(self, edition: str, choices: dict | None = None) -> list[str]:
        choices = choices or {}
        out = []
        for name, spec in self.profiles.items():
            key = self.profile_key(name)
            on = bool(choices[key]) if key in choices else edition in ((spec or {}).get("editions") or [])
            if on:
                out.append(name)
        return out

    def with_profiles(self, on: list[str]) -> Stack:
        """This stack with only the services of the parts that are on."""
        import copy
        if not self.profiles:
            return self
        other = copy.copy(self)
        other.services = [s for s in self.services if not s.get("profile") or s["profile"] in on]
        other.active_profiles = list(on)
        return other

    @property
    def compose(self) -> Path:
        return self.folder / "compose.yaml"

    def images(self) -> list[str]:
        return stack_images(self.compose)

    def available(self, edition: str, arch: str) -> bool:
        return edition in self.editions and arch in self.arch

    def default_for(self, edition: str) -> bool:
        """On before the person chose? ("default": true, false, or the editions where it is)."""
        if isinstance(self.default_on, list):
            return edition in self.default_on
        return bool(self.default_on)

    def meta(self) -> dict:
        """What the Control Center and Homepage need (JSON-safe)."""
        keep = ("id", "title", "about", "group", "editions", "required", "arch", "gpu", "order", "module", "services")
        return {**{k: getattr(self, k) for k in keep}, "default": self.default_on}


def check_stack(data: Any, folder: Path) -> list[str]:
    """Problems with a stack.json (empty when it is fine)."""
    from quorate.platform import ALL_EDITIONS
    if not isinstance(data, dict):
        return ["stack.json must be an object"]
    problems = []
    if data.get("id") != folder.name:
        problems.append(f"id must be the folder name ({folder.name})")
    if not STACK_ID.match(str(data.get("id", ""))):
        problems.append("id: lower-case letters, digits and -")
    if not data.get("editions") or set(data["editions"]) - set(ALL_EDITIONS):
        problems.append("editions: a list of edition ids")
    if set(data.get("arch") or ["x86_64"]) - {"x86_64", "aarch64"}:
        problems.append("arch: x86_64 and/or aarch64")
    default = data.get("default", False)
    if not (isinstance(default, bool) or (isinstance(default, list) and set(default) <= set(ALL_EDITIONS))):
        problems.append("default: true, false or a list of editions")
    if data.get("gpu", "none") not in GPU_VALUES:
        problems.append(f"gpu: one of {', '.join(GPU_VALUES)}")
    for name in list(data.get("secrets") or {}) + list(data.get("env") or {}):
        if not ENV_NAME.match(name):
            problems.append(f"{name}: environment names are upper-case")
    for s in data.get("settings") or []:
        if not s.get("key") or not ENV_NAME.match(str(s.get("env", ""))) or s.get("type") not in sch.INPUT_TYPES:
            problems.append(f"setting {s.get('key')!r}: needs key, type and env")
    profiles = data.get("profiles") or {}
    for name, spec in profiles.items():
        if not re.match(r"^[a-z][a-z0-9-]{0,31}$", str(name)) or not isinstance(spec, dict) or \
                set(spec.get("editions") or []) - set(ALL_EDITIONS):
            problems.append(f"profile {name!r}: a name, and the editions where it is on by default")
    for svc in data.get("services") or []:
        if not svc.get("name"):
            problems.append("every service needs a name")
        if svc.get("profile") and svc["profile"] not in profiles:
            problems.append(f"{svc.get('name')}: profile {svc['profile']!r} is not in profiles")
        if svc.get("route") and not re.match(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", str(svc["route"])):
            problems.append(f"{svc.get('name')}: route is one name label (letters, digits, -)")
        if svc.get("route") and not (svc.get("port") or svc.get("upstream")):
            problems.append(f"{svc.get('name')}: a routed service needs a port")
        oidc = svc.get("oidc")
        if oidc and not (isinstance(oidc, dict) and oidc.get("client")):
            problems.append(f"{svc.get('name')}: oidc needs a client")
    if not (folder / "compose.yaml").is_file():
        problems.append("compose.yaml is missing")
    return problems


def discover(source: Path) -> dict[str, Stack]:
    """Every stack under `source` (src/stacks or /usr/share/quorate/stacks), ordered by "order" then id. A folder
    with a broken stack.json is left out (tests catch that)."""
    found = []
    for meta in sorted(Path(source).glob("*/stack.json")):
        try:
            data = json.loads(meta.read_text())
        except (OSError, ValueError):
            continue
        if check_stack(data, meta.parent):
            continue
        found.append(Stack(data, meta.parent))
    found.sort(key=lambda s: (s.order, s.id))
    return {s.id: s for s in found}


def switch_markers(text: str, *, gpu: bool, dri: bool) -> str:
    """Switch the optional lines of a compose file on: '#gpu ' (NVIDIA) and '#dri ' (/dev/dri) markers."""
    out = []
    for line in text.splitlines():
        if line.startswith("#gpu ") and gpu:
            line = line[5:]
        elif line.startswith("#dri ") and dri:
            line = line[5:]
        out.append(line)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def read_env(path: Path) -> dict[str, str]:
    values = {}
    try:
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                values[key.strip()] = value
    except OSError:
        pass
    return values


def env_text(env: dict) -> str:
    lines = ["# Made by Quorate Setup. Secrets here were made on this server; keep this file private (mode 600)."]
    lines += [f"{k}={v}" if ENV_SAFE.match(v) else f"{k}='{v}'" for k, v in sorted(env.items())]
    return "\n".join(lines) + "\n"


def stack_images(compose: Path) -> list[str]:
    """The images a stack's compose file uses, in order."""
    try:
        text = Path(compose).read_text()
    except OSError:
        return []
    return list(dict.fromkeys(IMAGE_LINE.findall(text)))


# Where an image registry's downloads come from (the names a server needs over HTTPS to pull from it; an egress
# allow-list must hold them). Others: the registry's own name.
REGISTRY_HOSTS = {
    "docker.io": ("registry-1.docker.io", "auth.docker.io", "production.cloudflare.docker.com"),
    "ghcr.io": ("ghcr.io", "pkg-containers.githubusercontent.com"),
    "lscr.io": ("lscr.io", "ghcr.io", "pkg-containers.githubusercontent.com"),
    "quay.io": ("quay.io", "cdn01.quay.io", "cdn02.quay.io", "cdn03.quay.io"),
    "nvcr.io": ("nvcr.io", "authn.nvidia.com"),
    "registry.gitlab.com": ("registry.gitlab.com", "gitlab.com"),
}


def image_registry(ref: str) -> str:
    """The registry an image reference pulls from (docker.io for short names)."""
    first, _, rest = ref.partition("/")
    return first if rest and ("." in first or ":" in first or first == "localhost") else "docker.io"


def registry_hosts(refs: list[str]) -> list[str]:
    """The host names pulling these images reaches (HTTPS)."""
    out: list[str] = []
    for ref in refs:
        reg = image_registry(ref)
        for host in REGISTRY_HOSTS.get(reg, (reg,)):
            if host not in out:
                out.append(host)
    return out


def images_on_disk(refs: list[str], directory: Path | None = None) -> list[str]:
    """The ones the offline install image brought that are not loaded yet (quorate-images loads them)."""
    directory = Path(paths.IMAGES_DIR) if directory is None else Path(directory)
    try:
        index = json.loads((directory / "index.json").read_text()).get("images") or {}
    except (OSError, ValueError, AttributeError):
        return []
    return [r for r in refs if isinstance(index.get(r), dict) and index[r].get("file")
            and (directory / str(index[r]["file"])).is_file()]


def host_folders(compose_text: str) -> list[Path]:
    """The /srv/appdata/... folders a compose file binds into its containers."""
    found: list[Path] = []
    for match in re.finditer(r"(?:^\s*-\s*|[\[,]\s*)[\"']?(/srv/appdata/[^:\s\"']+):", compose_text, re.M):
        path = Path(match.group(1))
        if path not in found:
            found.append(path)
    return found


def allowed_hosts(host: str, hostname: str, extra: list[str]) -> str:
    names = [host, hostname, f"{hostname}.local", "localhost", "127.0.0.1"] + list(extra)
    seen: list[str] = []
    for name in names:
        if name and name not in seen:
            seen.append(name)
    return ",".join(f"{n}:3000" for n in seen)


def homepage_id(name: str) -> str:
    """The HTML id Homepage gives a service (custom.css draws its icon from it): "Uptime Kuma" -> "q-uptimekuma"."""
    return "q-" + re.sub(r"[^a-z0-9]", "", str(name).lower())


def homepage_config(stacks: list[Stack], host: str, domain: str | None = None,
                    theme: dict[str, str] | None = None) -> dict[str, str]:
    """Homepage's settings, services and docker files: one group per stack group. Links use the gateway names
    (https://<route>.<domain>) when a domain is given and the service has a route, else this server's address and
    port. `theme` (homepage_theme()) adds Quorate's settings.yaml and custom.css."""
    groups: dict[str, list[str]] = {}
    for stack in stacks:
        for svc in stack.services:
            if svc.get("homepage") is False or not svc.get("port"):
                continue
            if domain and svc.get("route"):
                href = f"https://{svc['route']}.{domain}{svc.get('path', '')}"
            else:
                href = f"{svc.get('scheme', 'http')}://{host}:{svc['port']}{svc.get('path', '')}"
            entry = (f"    - {svc['name']}:\n"
                     f"        id: {homepage_id(svc['name'])}\n"
                     f"        href: {json.dumps(href)}\n"
                     f"        description: {json.dumps(svc.get('about', ''))}\n")
            if svc.get("container"):
                entry += f"        server: local\n        container: {svc['container']}\n"
            groups.setdefault(stack.group, []).append(entry)
    groups.setdefault("System", []).append(
        f"    - Cockpit:\n        id: q-cockpit\n        href: {json.dumps(f'https://{host}:9090')}\n"
        f"        description: {json.dumps('The server: storage, updates, logs, a terminal - and Quorate Setup')}\n")
    services = "# Made by Quorate Setup; edit freely - it is only written when missing.\n"
    for group, items in groups.items():
        services += f"- {group}:\n" + "".join(items)
    out = {
        "settings.yaml": "title: Quorate\nheaderStyle: clean\nlayout:\n  System:\n    style: row\n    columns: 4\n",
        "services.yaml": services,
        "docker.yaml": "local:\n  socket: /var/run/docker.sock\n",
        "widgets.yaml": "- resources:\n    cpu: true\n    memory: true\n    disk: /\n- datetime:\n    format:\n"
                        "      timeStyle: short\n",
        "bookmarks.yaml": "[]\n",
    }
    if theme:
        out.update(theme)
    return out


HOMEPAGE_THEME = "homepage-theme"
THEME_MARK = "/* quorate-theme"          # first line of a custom.css Quorate still looks after


LEVEL_COLORS = {"CUI": "#502B85", "UNCLASSIFIED": "#007A33"}     # src/brand/tokens.json "classification"


def homepage_theme(core: Stack | None, *, dod: bool = False, mode: str = "dark", level: str | None = None) -> dict[str, str]:
    """Quorate's look for Homepage (U4, src/stacks/core/homepage-theme/): settings.yaml for the edition and a
    custom.css made of the theme and the app icons. DOD: classification strips at `level` (CUI unless it is
    UNCLASSIFIED: over-marking is the safe side). Empty when the theme folder is missing."""
    folder = Path(core.folder) / HOMEPAGE_THEME if core is not None else None
    if folder is None or not folder.is_dir():
        return {}
    try:
        settings = (folder / ("settings-dod.yaml" if dod else "settings.yaml")).read_text()
        css = (folder / ("quorate-dod.css" if dod else "quorate.css")).read_text()
        icons = (folder / "icons.css").read_text() if (folder / "icons.css").is_file() else ""
    except OSError:
        return {}
    if mode == "light":
        settings = re.sub(r"(?m)^theme: dark$", "theme: light", settings)
    if dod and str(level or "").upper() == "UNCLASSIFIED":
        css = css.replace('content: "CUI"', 'content: "UNCLASSIFIED"').replace(
            f"--q-level-bg: {LEVEL_COLORS['CUI']}", f"--q-level-bg: {LEVEL_COLORS['UNCLASSIFIED']}")
    return {"settings.yaml": settings, "custom.css": css.rstrip("\n") + "\n\n" + icons}


# ------------------------------------------------------------------------------------------------- the manager
class StackManager:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._known: dict[str, Stack] | None = None
        self._base: dict | None = None
        self._network_ok = False

    # -------------------------------------------------------------------------------------------- what there is
    def known(self) -> dict[str, Stack]:
        """Every stack, whatever the edition."""
        if self._known is None:
            self._known = discover(self.ctx.stack_sources)
        return self._known

    def profile_choices(self) -> dict:
        """The parts chosen (the stacks module's saved choices, or the ones being applied now)."""
        if getattr(self, "_profile_choices", None) is not None:
            return self._profile_choices
        return dict(((self.ctx.store.data.get("modules") or {}).get("stacks")) or {})

    def set_profile_choices(self, choices: dict | None) -> None:
        self._profile_choices = dict(choices) if choices is not None else None

    def all(self) -> dict[str, Stack]:
        """The stacks of this edition and arch (their services: those of the parts that are on)."""
        choices = self.profile_choices()
        return {i: s.with_profiles(s.profiles_on(self.ctx.edition, choices)) for i, s in self.known().items()
                if s.available(self.ctx.edition, self.ctx.arch)}

    def get(self, stack_id: str) -> Stack:
        stack = self.all().get(stack_id)
        if stack is None:
            raise SetupError(f"There is no {stack_id!r} stack in this edition.")
        return stack

    def target(self, stack_id: str) -> str:
        return f"{paths.STACKS_DIR}/{stack_id}"

    def is_installed(self, stack_id: str) -> bool:
        return self.ctx.exists(f"{self.target(stack_id)}/compose.yaml")

    # -------------------------------------------------------------------------------------------- environment
    def owner(self) -> tuple[int, int]:
        """(PUID, PGID): the administrator and the media group (gid 13000), as Quorate 1."""
        ctx = self.ctx
        user = ctx.users.user(ctx.user or ctx.store.data.get("user") or "")
        gid = ctx.users.gid("media")
        if user is None:
            core = read_env(ctx.path(f"{self.target('core')}/.env"))
            if core.get("PUID", "").isdigit():
                return int(core["PUID"]), int(core.get("PGID", MEDIA_GID) or MEDIA_GID)
            raise SetupError("Quorate does not know the administrator account yet: run the setup from the Control "
                             "Center first.")
        return user["uid"], gid if gid is not None else MEDIA_GID

    def base_env(self) -> dict[str, str]:
        if self._base is None:
            uid, gid = self.owner()
            tz = (self.ctx.run(["timedatectl", "show", "-p", "Timezone", "--value"], check=False).stdout or "")
            self._base = {"PUID": str(uid), "PGID": str(gid), "TZ": tz.strip() or "UTC",
                          "QUORATE_BIND": "127.0.0.1" if self.ctx.is_dod else "0.0.0.0",
                          "QUORATE_DOMAIN": self.ctx.domain}
        return dict(self._base)

    def settings_schema(self, stack: Stack) -> dict:
        return {"fields": stack.settings}

    def _store_name(self, stack: Stack, env_name: str) -> str:
        return f"stacks.{stack.id}.{env_name.lower()}"

    def _secret_spec(self, spec: Any) -> tuple[int, str]:
        if isinstance(spec, dict):
            return int(spec.get("bytes", 24)), str(spec.get("kind", "hex"))
        return int(spec or 24), "hex"

    def env_for(self, stack: Stack, existing: dict[str, str], settings: dict | None = None,
                extra: dict | None = None) -> dict[str, str]:
        """The .env of a stack (see the module docstring for the order)."""
        ctx = self.ctx
        env = dict(existing)
        env.update(self.base_env())
        for key, value in stack.env.items():
            env.setdefault(key, value)
        if stack.profiles:                       # the optional parts that are on (R1-013)
            env["COMPOSE_PROFILES"] = ",".join(stack.profiles_on(ctx.edition, self.profile_choices()))
        for name, spec in stack.secrets.items():
            store = self._store_name(stack, name)
            if env.get(name):
                ctx.secrets.set(store, env[name])      # made by Quorate 1 or by hand: keep it
            else:
                nbytes, kind = self._secret_spec(spec)
                env[name] = ctx.secrets.get_or_create(store, nbytes, kind)
        given = dict(settings or {})
        checked = sch.validate(self.settings_schema(stack), given)
        for s in stack.settings:
            self._setting(stack, s, checked.get(s["key"]), s["key"] in given, env)
        for svc in stack.services:
            oidc = svc.get("oidc")
            if not oidc:
                continue
            client = ctx.identity.oidc_client(oidc["client"], oidc.get("redirect") or [], name=svc.get("name"),
                                              route=svc.get("route"), public=bool(oidc.get("public")))
            names = oidc.get("env") or {}
            if names.get("client_id"):
                env[names["client_id"]] = client.client_id
            if names.get("secret") and not client.public:
                env[names["secret"]] = client.secret()
            if names.get("issuer"):
                env[names["issuer"]] = client.issuer or ""
            if names.get("enabled"):
                env[names["enabled"]] = "true" if client.ready else "false"
        env.update({k: str(v) for k, v in (extra or {}).items()})
        for key, value in env.items():
            if not ENV_NAME.match(key) and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                raise SetupError(f"{key} is not a usable name in the stack's .env.")
            if not ENV_OK.match(value):
                raise SetupError(f"{key} cannot contain ' or a line break (they would break the stack's .env).")
        return env

    def _setting(self, stack: Stack, s: dict, value: Any, provided: bool, env: dict) -> None:
        name, kind = s["env"], s["type"]
        label = s.get("label") or s["key"]
        if kind == "toggle":
            if provided or name not in env:
                env[name] = s.get("true_value", "true") if value else s.get("false_value", "false")
        elif kind == "password":
            store = self._store_name(stack, name)
            if value:
                env[name] = value
                if s.get("generate"):
                    self.ctx.secrets.set(store, value)
            elif env.get(name):
                pass
            elif s.get("generate"):
                nbytes, how = self._secret_spec(s["generate"])
                env[name] = self.ctx.secrets.get_or_create(store, nbytes, how)
            else:
                env[name] = str(s.get("default", ""))
        else:
            if value not in (None, ""):
                value = str(value)
                prefixes = s.get("path_prefixes")
                if prefixes:
                    norm = os.path.normpath(value)
                    if not any(norm.startswith(p) for p in prefixes) or norm != value.rstrip("/"):
                        raise SetupError(s.get("error") or f"{label}: must be under {' or '.join(prefixes)}")
                env[name] = value
            elif not env.get(name) and "default" in s:
                env[name] = str(s["default"])
        if s.get("make_dirs") and env.get(name):
            uid, gid = int(env.get("PUID", 0)), int(env.get("PGID", 0))
            for sub in s["make_dirs"]:
                self.ctx.mkdir(f"{env[name]}/{sub}", owner=(uid, gid))

    def update_env(self, stack_id: str, values: dict[str, str]) -> bool:
        """Change some values in an installed stack's .env (True when it changed). Start the stack again yourself."""
        path = f"{self.target(stack_id)}/.env"
        env = read_env(self.ctx.path(path))
        new = {**env, **{k: str(v) for k, v in values.items()}}
        for key, value in values.items():
            if not ENV_OK.match(str(value)):
                raise SetupError(f"{key} cannot contain ' or a line break (they would break the stack's .env).")
        if new == env:
            return False
        return self.ctx.write_file(path, env_text(new), 0o600, backup=False)

    # -------------------------------------------------------------------------------------------- install
    def gpu_flags(self) -> tuple[bool, bool]:
        """(NVIDIA driver loaded, /dev/dri present) for the #gpu / #dri marker lines."""
        return self.ctx.exists("/proc/driver/nvidia/version"), self.ctx.path("/dev/dri").is_dir()

    def install(self, stack_id: str, *, settings: dict | None = None, env: dict | None = None) -> str:
        """Install (or update) a stack in /srv/stacks/<id>; its folder there."""
        ctx = self.ctx
        stack = self.get(stack_id)
        target = self.target(stack_id)
        ctx.mkdir(target)
        compose = f"{target}/compose.yaml"
        gpu, dri = self.gpu_flags()
        if not ctx.exists(compose):
            template = stack.compose.read_text()
            ctx.write_file(compose, switch_markers(template, gpu=gpu, dri=dri), 0o644, backup=False)
            ctx.say(f"Made the {stack_id} stack in {target}")
        else:
            current = ctx.read_file(compose) or ""
            switched = switch_markers(current, gpu=gpu, dri=dri)
            if switched != current:
                ctx.write_file(compose, switched, 0o644)
                ctx.say(f"Switched on the GPU lines in {compose}")
        override = f"{target}/compose.override.yaml"
        if stack.network and self._joins_network(ctx.read_file(compose) or ""):
            ctx.write_file(override, OVERRIDE, 0o644, backup=False)
        else:
            ctx.remove(override)
        existing = read_env(ctx.path(f"{target}/.env"))
        values = self.env_for(stack, existing, settings, env)
        ctx.write_file(f"{target}/.env", env_text(values), 0o600, backup=False)
        uid, gid = int(values["PUID"]), int(values["PGID"])
        # Docker would make missing bind-mount folders as root, which apps that run as the user cannot write to.
        for folder in host_folders(ctx.read_file(compose) or ""):
            if not ctx.exists(str(folder)):
                ctx.mkdir(str(folder), owner=(uid, gid))
        for entry in stack.folders:
            path, mode = (entry.get("path"), entry.get("mode")) if isinstance(entry, dict) else (entry, None)
            if path and not ctx.exists(path):
                ctx.mkdir(path, int(str(mode), 8) if mode else 0o2775, owner=(uid, gid))
        for item in stack.firewall:
            ctx.firewall.allow(item)
        self.register(stack)
        return target

    @staticmethod
    def _joins_network(compose_text: str) -> bool:
        """A stack whose services all use host networking has nothing to join."""
        services = len(re.findall(r"^\s{2}[A-Za-z0-9_.-]+:\s*$", compose_text.split("services:", 1)[-1], re.M))
        host = len(re.findall(r"^\s+network_mode:\s*[\"']?host", compose_text, re.M))
        return services == 0 or host < services

    def register(self, stack: Stack) -> None:
        """The gateway routes of its services (OIDC clients are asked for in env_for)."""
        for svc in stack.services:
            route = svc.get("route")
            if not route:
                continue
            upstream = svc.get("upstream") or f"{svc.get('scheme', 'http')}://127.0.0.1:{svc['port']}"
            self.ctx.gateway.add_route(route, upstream, title=svc.get("name"), stack=stack.id,
                                       websocket=svc.get("websocket", True), max_body=str(svc.get("max_body", "0")))

    # -------------------------------------------------------------------------------------------- run
    def compose_cmd(self, stack_id: str, *args: str) -> list[str]:
        target = str(self.ctx.path(self.target(stack_id)))
        cmd = ["docker", "compose", "--project-directory", target, "-f", f"{target}/compose.yaml"]
        if self.ctx.exists(f"{self.target(stack_id)}/compose.override.yaml"):
            cmd += ["-f", f"{target}/compose.override.yaml"]
        return cmd + list(args)

    def ensure_network(self) -> None:
        """The external Docker network every stack joins."""
        if self._network_ok:
            return
        if self.ctx.run(["docker", "network", "inspect", NETWORK], check=False, timeout=30).returncode != 0:
            self.ctx.run(["docker", "network", "create", "--label", "com.quorate.network=1", NETWORK], timeout=60)
            self.ctx.say(f"Made the shared Docker network {NETWORK}")
        self._network_ok = True

    def load_images(self, stack_id: str) -> tuple[int, int]:
        """Load this stack's images that the offline install image brought; (loaded or waiting, all)."""
        refs = stack_images(self.ctx.path(f"{self.target(stack_id)}/compose.yaml"))
        local = images_on_disk(refs, self.ctx.path(paths.IMAGES_DIR))
        if local:
            self.ctx.stream([f"{paths.LIBEXEC}/quorate-images", "load", *local])
        return len(local), len(refs)

    def up(self, stack_id: str) -> int:
        """Start (or update) an installed stack; docker compose's exit code. Its output is streamed."""
        if not self.is_installed(stack_id):
            raise SetupError(f"The {stack_id} stack is not set up yet.")
        self.ensure_network()
        local, total = self.load_images(stack_id)
        if total and local == total:
            self.ctx.say(f"Starting {stack_id}")
            return self.ctx.stream(self.compose_cmd(stack_id, "up", "-d", "--remove-orphans", "--quiet-pull"))
        # Online: the images that are not here yet are downloaded (the first time). Say from where: a server with an
        # egress allow-list (DOD) must allow those names.
        refs = stack_images(self.ctx.path(f"{self.target(stack_id)}/compose.yaml"))
        regs = list(dict.fromkeys(image_registry(r) for r in refs))
        self.ctx.say(f"Starting {stack_id} (the first time, its images are downloaded from {', '.join(regs) or 'their registries'}"
                     ": this needs the internet and can take a while)")
        rc = self.ctx.stream(self.compose_cmd(stack_id, "up", "-d", "--remove-orphans", "--quiet-pull"))
        if rc != 0 and refs:
            self.ctx.warn(f"{stack_id} did not start. If its images could not be downloaded: this server must reach "
                          f"{', '.join(registry_hosts(refs))} over HTTPS (port 443)"
                          + (" - with the egress allow-list on (Network), allow these names" if self.ctx.is_dod else "")
                          + ", or install from the offline image, which carries the images.")
        return rc

    def down(self, stack_id: str) -> int:
        if not self.is_installed(stack_id):
            return 0
        return self.ctx.stream(self.compose_cmd(stack_id, "down"))

    # -------------------------------------------------------------------------------------------- state
    def containers(self) -> list[dict]:
        proc = self.ctx.run(["docker", "ps", "-a", "--format", "{{json .}}"], check=False, timeout=30)
        rows = []
        for line in (proc.stdout or "").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
        return rows

    def states(self, rows: list[dict] | None = None) -> dict[str, dict]:
        rows = self.containers() if rows is None else rows
        out = {}
        for name in self.all():
            label = f"com.docker.compose.project={name}"
            mine = [r for r in rows if label in (r.get("Labels") or "").split(",")]
            out[name] = {
                "made": self.is_installed(name),
                "containers": len(mine),
                "running": sum(1 for r in mine if r.get("State") == "running"),
                "unhealthy": sum(1 for r in mine if "unhealthy" in (r.get("Status") or "")),
            }
        return out
