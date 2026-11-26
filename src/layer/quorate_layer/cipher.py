"""An existing CIPHER on this machine (the kit in e.g. /home/<user>/cipher, run with scripts/linux-amd64.sh).

The layer first LOOKS at it: which folder, which version, whether it runs, which ports it holds. By default
(Jim, 26 Nov) `install` then takes it over when it is there and answers: it moves it behind Quorate's gateway, with
the backup and automatic rollback below. --keep-cipher-port (or adopt_cipher=False) leaves it on its own ports, with
nothing in its folder written and none of its containers started, stopped or restarted; --adopt-cipher insists
(an error when there is no CIPHER that answers).

Taking it over uses only CIPHER's own documented setting (CIPHER_HTTP_PORT may be "address:port" since CIPHER
0.13.0) and CIPHER's own start script:

  1. CIPHER must answer now (http://127.0.0.1[:port]/api/health); 8190 (and 8191 for HTTPS) must be free.
  2. .env is copied to <cipher>/backups/ and /var/lib/quorate/layer/ (same mode).
  3. CIPHER_HTTP_PORT=127.0.0.1:8190 (and CIPHER_HTTPS_PORT=127.0.0.1:8191 when CIPHER_TLS is on) are set in .env;
     every other line stays byte for byte.
  4. `scripts/linux-amd64.sh start`, as the folder's owner, recreates its front door on the new port.
  5. CIPHER must answer on 127.0.0.1:8190 within a few minutes; then the gateway takes ports 80/443 and sends
     https://cipher.<domain> and the machine's bare address to it, so old bookmarks keep working.
  If 4 or 5 (or the gateway) fails: the .env from step 2 is put back byte for byte, CIPHER is started again and must
  answer on its old address. The result is recorded in /etc/quorate/layer.json.
"""

from __future__ import annotations

import glob
import os
import re
from pathlib import Path
from typing import Any

from quorate_layer.host import Host, LayerError, stamp

HTTP_PORT = 8190            # blueprint 3.5: CIPHER 8190-8199 (loopback)
HTTPS_PORT = 8191
SEARCH = ("/home/*/cipher", "/home/*/CIPHER", "/opt/cipher", "/srv/cipher", "/root/cipher")
SCRIPT = "scripts/linux-amd64.sh"
COMMENT = "# Quorate layer: CIPHER behind the Quorate gateway (quorate-layer uninstall puts it back)"
BACKUP_DIR = "/var/lib/quorate/layer"
START_TIMEOUT = 1800
HEALTH_WAIT = 300


def parse_env(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().replace("\r", "")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key.strip()] = value
    return out


def set_env(text: str, values: dict[str, str | None]) -> str:
    """.env with these keys set (None: the key removed); every other line kept exactly, line endings too."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    done: set[str] = set()
    out = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in values:
            if key in done:
                continue                       # a repeated key: the first one wins, as it will hold the value
            done.add(key)
            if values[key] is not None:
                out.append(f"{key}={values[key]}{newline}")
            continue
        out.append(line)
    rest = [k for k in values if k not in done and values[k] is not None]
    if rest:
        if out and not out[-1].endswith(("\n", "\r\n")):
            out[-1] += newline
        out.append(f"{COMMENT}{newline}")
        out += [f"{k}={values[k]}{newline}" for k in rest]
    return "".join(out)


def port_of(value: str | None, default: int) -> int:
    """CIPHER's kit_port: the part after the last ':' when it is a number, else the standard port."""
    tail = (value or "").rsplit(":", 1)[-1].strip()
    return int(tail) if re.fullmatch(r"\d{1,5}", tail) else default


def tls_on(env: dict[str, str]) -> bool:
    return env.get("CIPHER_TLS", "").strip().lower() in ("1", "true", "yes")


def health_url(env: dict[str, str]) -> str:
    if tls_on(env):
        port = port_of(env.get("CIPHER_HTTPS_PORT"), 443)
        return f"https://127.0.0.1{'' if port == 443 else f':{port}'}/api/health"
    port = port_of(env.get("CIPHER_HTTP_PORT"), 80)
    return f"http://127.0.0.1{'' if port == 80 else f':{port}'}/api/health"


def is_cipher(host: Host, folder: str) -> bool:
    compose = host.read_file(f"{folder}/docker-compose.yml") or ""
    return "cipher-proxy" in compose and host.exists(f"{folder}/{SCRIPT}")


def containers(host: Host) -> list[dict]:
    import json
    if host.which("docker") is None:
        return []
    proc = host.run(["docker", "ps", "-a", "--format", "{{json .}}"], timeout=30)
    rows = []
    for line in (proc.stdout or "").splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return rows


def labels(row: dict) -> dict[str, str]:
    out = {}
    for part in (row.get("Labels") or "").split(","):
        key, _, value = part.partition("=")
        out[key.strip()] = value.strip()
    return out


def detect(host: Host, hint: str | None = None, remembered: str | None = None) -> dict:
    """{"found": False} or {"found", "dir", "version", "owner", "project", "tls", "http_value", "https_value",
    "running", "containers", "ports", "health_url", "adopted"}."""
    if hint and not is_cipher(host, hint.rstrip("/")):
        raise LayerError(f"No CIPHER kit in {hint} (no docker-compose.yml with cipher-proxy and {SCRIPT}).")
    rows = containers(host)
    candidates: list[str] = []
    for folder in (hint, remembered):
        if folder:
            candidates.append(folder.rstrip("/"))
    for row in rows:
        lab = labels(row)
        if "cipher" in (row.get("Names") or "") or lab.get("com.docker.compose.service", "").startswith("cipher-"):
            wd = lab.get("com.docker.compose.project.working_dir")
            if wd:
                candidates.append(wd.rstrip("/"))
    for pattern in SEARCH:
        for real in sorted(glob.glob(str(host.path(pattern)))):
            candidates.append("/" + str(Path(real).relative_to(host.root)) if str(host.root) != "/" else real)
    folder = next((c for c in dict.fromkeys(candidates) if is_cipher(host, c)), None)
    if folder is None:
        return {"found": False}
    env = parse_env(host.read_file(f"{folder}/.env") or "")
    mine = []
    project = ""
    for row in rows:
        lab = labels(row)
        if lab.get("com.docker.compose.project.working_dir", "").rstrip("/") == folder:
            mine.append(row)
            project = project or lab.get("com.docker.compose.project", "")
    owner = host.owner_of(folder)
    running = [r.get("Names", "") for r in mine if r.get("State") == "running"]
    published = sorted({int(p) for r in mine for p in re.findall(r":(\d+)->", r.get("Ports") or "")})
    return {
        "found": True, "dir": folder, "version": (host.read_file(f"{folder}/VERSION") or "").strip(),
        "owner": host.user_name(owner[0]) if owner else None, "uid": owner[0] if owner else None,
        "project": project or os.path.basename(folder).lower(),
        "tls": tls_on(env), "http_value": env.get("CIPHER_HTTP_PORT"), "https_value": env.get("CIPHER_HTTPS_PORT"),
        "running": bool(running), "containers": sorted(r.get("Names", "") for r in mine), "ports": published,
        "health_url": health_url(env),
        "adopted": env.get("CIPHER_HTTP_PORT", "").strip() == f"127.0.0.1:{HTTP_PORT}",
    }


def healthy(host: Host, url: str, wait: float = 0, every: float = 5) -> bool:
    """CIPHER answers 200 on url (within `wait` seconds)."""
    waited = 0.0
    while True:
        if host.http(url) == 200:
            return True
        if waited >= wait:
            return False
        host.sleep(every)
        waited += every


def start(host: Host, info: dict) -> int:
    """CIPHER's own start script, as the folder's owner (it waits until CIPHER answers, and says so)."""
    cmd = ["bash", SCRIPT, "start"]
    if info.get("owner") and info.get("uid") not in (None, 0):
        cmd = ["runuser", "-u", info["owner"], "--"] + cmd
    host.say(f"Starting CIPHER with its own script ({info['dir']}/{SCRIPT} start)")
    return host.stream(cmd, prefix="· CIPHER: ", cwd=str(host.path(info["dir"])))


def new_values(info: dict) -> dict[str, str]:
    values = {"CIPHER_HTTP_PORT": f"127.0.0.1:{HTTP_PORT}"}
    if info.get("tls"):
        values["CIPHER_HTTPS_PORT"] = f"127.0.0.1:{HTTPS_PORT}"
    return values


def upstream(info: dict) -> str:
    return f"https://127.0.0.1:{HTTPS_PORT}" if info.get("tls") else f"http://127.0.0.1:{HTTP_PORT}"


def moved_health_url(info: dict) -> str:
    return f"{upstream(info)}/api/health"


class Adoption:
    """Move CIPHER behind the gateway, or put it back; see the module docstring."""

    def __init__(self, host: Host, info: dict) -> None:
        self.host = host
        self.info = info
        self.env_path = f"{info['dir']}/.env"
        self.backup: str | None = None
        self.original_bytes: bytes | None = None

    def preflight(self, ports: dict[int, list]) -> None:
        if not self.info.get("found"):
            raise LayerError("--adopt-cipher: no CIPHER kit was found on this machine (--cipher-dir DIR names it).")
        if self.info.get("adopted"):
            return
        if not self.host.exists(self.env_path):
            raise LayerError(f"--adopt-cipher: {self.env_path} is missing (start CIPHER once with its own script "
                             "first, so it makes its settings).")
        if not healthy(self.host, self.info["health_url"]):
            raise LayerError(f"--adopt-cipher: CIPHER does not answer now ({self.info['health_url']}). Start it with "
                             f"its own script first; the layer only moves a CIPHER that works.")
        busy = [p for p in ((HTTP_PORT, HTTPS_PORT) if self.info.get("tls") else (HTTP_PORT,)) if p in ports]
        if busy:
            raise LayerError(f"--adopt-cipher: port {', '.join(map(str, busy))} on this machine is already used.")

    def move(self) -> None:
        """Steps 2-5. Raises LayerError after a rollback when CIPHER does not come back on the new port."""
        host = self.host
        self.original_bytes = host.read_bytes(self.env_path)
        if self.original_bytes is None:
            raise LayerError(f"Cannot read {self.env_path}.")
        text = self.original_bytes.decode("utf-8", errors="surrogateescape")
        mode = (host.path(self.env_path).stat().st_mode & 0o777) if host.exists(self.env_path) else 0o600
        owner = host.owner_of(self.env_path)
        when = stamp()
        self.backup = f"{BACKUP_DIR}/cipher.env.{when}"
        host.mkdir(BACKUP_DIR, 0o700)
        host.write_file(self.backup, self.original_bytes, mode, backup=False, what="copy of CIPHER's settings")
        host.write_file(f"{self.info['dir']}/backups/quorate-adopt-{when}.env", self.original_bytes, mode,
                        backup=False, owner=owner, what="copy of CIPHER's settings, in CIPHER's backups folder")
        changed = set_env(text, new_values(self.info)).encode("utf-8", errors="surrogateescape")
        host.write_file(self.env_path, changed, mode, backup=False, owner=owner,
                        what=f"CIPHER_HTTP_PORT=127.0.0.1:{HTTP_PORT}")
        host.say(f"CIPHER's front door moves to 127.0.0.1:{HTTP_PORT} (its settings were copied to {self.backup})")
        if host.dry_run:
            return
        rc = start(host, self.info)
        if rc != 0 or not healthy(host, moved_health_url(self.info), wait=HEALTH_WAIT):
            why = f"its start script ended with {rc}" if rc != 0 else \
                f"it did not answer on {moved_health_url(self.info)}"
            self.rollback(why)
            raise LayerError(f"CIPHER could not be moved behind the gateway ({why}); it was put back as it was.")
        host.say(f"CIPHER answers on {moved_health_url(self.info)}")

    def rollback(self, why: str) -> bool:
        """The .env from before, byte for byte, and CIPHER started again. True when it answers on its old address."""
        host = self.host
        host.warn(f"Putting CIPHER back as it was ({why})")
        if self.original_bytes is None:
            return False
        mode = (host.path(self.env_path).stat().st_mode & 0o777) if host.exists(self.env_path) else 0o600
        host.write_file(self.env_path, self.original_bytes, mode, backup=False, owner=host.owner_of(self.env_path),
                        what="CIPHER's settings from before")
        if host.dry_run:
            return True
        rc = start(host, self.info)
        ok = rc == 0 and healthy(host, self.info["health_url"], wait=HEALTH_WAIT)
        if ok:
            host.say(f"CIPHER is back as before and answers on {self.info['health_url']}")
        else:
            host.warn(f"CIPHER did not answer on {self.info['health_url']} after it was put back. Its settings are "
                      f"as before ({self.backup}); start it with: cd {self.info['dir']} && ./{SCRIPT} start")
        return ok


def move_back(host: Host, info: dict, original: dict[str, Any]) -> bool:
    """Uninstall: CIPHER's two port settings back to what they were before adoption (other changes CIPHER made to
    its .env since then are kept), CIPHER started again, answering on its old address."""
    env_path = f"{info['dir']}/.env"
    data = host.read_bytes(env_path)
    if data is None:
        host.warn(f"{env_path} is missing: CIPHER was not touched")
        return False
    text = data.decode("utf-8", errors="surrogateescape")
    restored = set_env(text, {k: original.get(k) for k in ("CIPHER_HTTP_PORT", "CIPHER_HTTPS_PORT")})
    restored = "".join(line for line in restored.splitlines(keepends=True) if line.rstrip("\r\n") != COMMENT)
    mode = host.path(env_path).stat().st_mode & 0o777
    host.write_file(env_path, restored.encode("utf-8", errors="surrogateescape"), mode,
                    backup=False, owner=host.owner_of(env_path), what="CIPHER's own ports again")
    if host.dry_run:
        return True
    old = dict(parse_env(restored))
    rc = start(host, info)
    url = health_url(old)
    if rc == 0 and healthy(host, url, wait=HEALTH_WAIT):
        host.say(f"CIPHER is on its own ports again and answers on {url}")
        return True
    host.warn(f"CIPHER did not answer on {url}; start it with: cd {info['dir']} && ./{SCRIPT} start")
    return False
