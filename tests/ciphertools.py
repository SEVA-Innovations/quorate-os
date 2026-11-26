"""Helpers for the CIPHER tests (tests/test_cipher_*.py): a small stand-in kit (no CIPHER code in it), the real kit when
this machine has one (never copied into the repository), and a fake `docker` / `curl` for running CIPHER's own
scripts against a temporary copy of the kit."""
from __future__ import annotations

import json
import os
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
REAL_KIT = Path(os.environ.get("QUORATE_CIPHER_KIT", "/opt/quorate-dev/pkg/CIPHER-0.20.1.zip"))
CODE = "Wx7k-Pq2M-Hn4R-Zt8B"            # a setup code as CIPHER's gen-secrets.sh makes them (made up)

COMPOSE = """name: cipher
services:
  cipher-setup:
    image: ${CIPHER_IMAGE_PREFIX:-cipher}-setup:${CIPHER_IMAGE_TAG:-dev}
  cipher-db:
    image: postgres:16
  mediamtx:
    image: ${CIPHER_IMAGE_PREFIX:-cipher}-mediamtx:${CIPHER_IMAGE_TAG:-dev}
    ports:
      - "${GOPRO_RTMP_BIND:-0.0.0.0}:${GOPRO_RTMP_PORT:-1935}:1935"
      - "8189:8189/udp"
  cipher-api:
    image: ${CIPHER_IMAGE_PREFIX:-cipher}-api:${CIPHER_IMAGE_TAG:-dev}
  cipher-proxy:
    image: ${CIPHER_IMAGE_PREFIX:-cipher}-proxy:${CIPHER_IMAGE_TAG:-dev}
    ports:
      - "${CIPHER_HTTP_PORT:-80}:80"
volumes:
  cipher-db-data:
"""
ENV_EXAMPLE = """# stand-in .env.example
POSTGRES_PASSWORD=cipher
# CIPHER_HTTP_PORT=80
CIPHER_TLS=0
JWT_SECRET=change-me
# CIPHER_ADMIN_SETUP=
# GOPRO_RTMP_BIND=127.0.0.1
LEMONADE_URL=
"""


def make_kit(path: Path, version: str = "0.20.1", prefix: str = "CIPHER/", extra: dict | None = None) -> Path:
    """A zip that looks like a CIPHER kit (the files the module checks), with stand-in scripts."""
    files = {"VERSION": version + "\n", "docker-compose.yml": COMPOSE, ".env.example": ENV_EXAMPLE,
             "scripts/linux-amd64.sh": "#!/usr/bin/env bash\necho stand-in\n", "scripts/kit-lib.sh": "# stand-in\n",
             "scripts/gen-secrets.sh": "#!/bin/sh\n", "scripts/cipher_heal.py": "print('heal')\n",
             "README-INSTALL.txt": "stand-in\n", **(extra or {})}
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, text in files.items():
            info = zipfile.ZipInfo(prefix + name)
            info.external_attr = (0o755 if name.endswith(".sh") else 0o644) << 16
            z.writestr(info, text)
    return path


def start_reply(code: str = CODE, rc: int = 0):
    """A FakeRunner reply for `bash <kit>/scripts/linux-amd64.sh ...`: like CIPHER's start, it makes the setup code
    in .env (gen-secrets.sh) and prints it in its boxes."""
    def reply(cmd, _input):
        root = Path(cmd[1]).parents[1]
        env = root / ".env"
        if env.exists() and "start" in cmd and "CIPHER_SETUP_CODE=" not in env.read_text():
            env.write_text(env.read_text() + f"CIPHER_SETUP_CODE={code}\nINITIAL_ADMIN_PASSWORD=\n")
        out = ("CIPHER version 0.20.1\n  CIPHER_SETUP_CODE           generated (the administrator is made in the browser)\n"
               f"        setup code: {code}\n   Setup code:  {code}\nCIPHER is up (AMD64, processor only).\n")
        return rc, out, ""
    return reply


FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write(json.dumps(["docker"] + args) + "\n")
def out(text="", rc=0):
    sys.stdout.write(text)
    sys.exit(rc)
if args[:1] == ["info"]:
    out("29.0.0\n" if "--format" in args else "Server Version: 29.0.0\nRuntimes: runc\n")
if args[:2] == ["compose", "version"]:
    out("Docker Compose version v2.40.3\n")
if args[:2] == ["buildx", "version"]:
    out("github.com/docker/buildx v0.29.1\n")
if args[:2] == ["volume", "ls"] or args[:1] == ["ps"]:
    out("")
if args[:2] == ["image", "inspect"]:
    out("", 1)
if args[:1] == ["inspect"]:
    fmt = args[args.index("--format") + 1] if "--format" in args else ""
    if "Health" in fmt:
        out("/cipher-db|running|\n/cipher-api|running|healthy\n/cipher-proxy|running|healthy\n")
    out("", 1)
if args[:1] == ["compose"]:
    if "config" in args:
        out("name: cipher\nservices:\n  cipher-db:\n    image: postgres:16\nvolumes:\n  cipher-db-data:\n    name: cipher_cipher-db-data\n")
    if "exec" in args and "first-admin-needed" in args:
        out("", 0)
    if "ps" in args:
        out("")
    out("")
out("")
'''
FAKE_CURL = '#!/bin/sh\necho "curl $*" >> "$FAKE_LOG"\nexit 0\n'


def fake_bin(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        p = folder / name
        p.write_text(text)
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return folder


def fake_calls(log: Path) -> list[list[str]]:
    calls = []
    for line in log.read_text().splitlines() if log.exists() else []:
        calls.append(json.loads(line) if line.startswith("[") else line.split())
    return calls
