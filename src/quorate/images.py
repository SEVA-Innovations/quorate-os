"""Quorate Images - the app images that came on the offline install image (quorate-images; moved here from
src/libexec/quorate-images, unchanged).

The offline installer (build.sh --offline) carries every app's container image, so Quorate Setup needs no internet
for them. The installer copies them to /var/lib/quorate/images (one zstd-compressed `docker save` archive per image,
listed in index.json); this loads them into Docker, and deletes each archive once Docker has its image.

  quorate-images load --all            every image still waiting (quorate-images.service, at start-up)
  quorate-images load IMAGE...         these images, when they are waiting (Quorate Setup, before a stack starts)
  quorate-images status                JSON: images waiting, loaded, and their size

An image that is not here (the game servers', or after the archive was loaded and the image later removed) is
pulled from the internet by Docker as before. Only one load runs at a time (a lock in /run).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

IMAGES_DIR = Path(os.environ.get("QUORATE_IMAGES_DIR", "/var/lib/quorate/images"))
INDEX = "index.json"
LOCK = Path(os.environ.get("QUORATE_IMAGES_LOCK", "/run/quorate-images.lock"))
DOCKER = os.environ.get("QUORATE_DOCKER", "docker")


def say(text: str) -> None:
    print(text, flush=True)


def read_index(directory: Path | None = None) -> dict:
    """{"images": {ref: {"file": name, "sha256": hex, "bytes": n}}} - an empty one when there is none."""
    directory = IMAGES_DIR if directory is None else directory
    try:
        doc = json.loads((directory / INDEX).read_text())
    except (OSError, ValueError):
        return {"images": {}}
    images = doc.get("images") if isinstance(doc, dict) else None
    return {"images": images if isinstance(images, dict) else {}}


def write_index(doc: dict, directory: Path | None = None) -> None:
    directory = IMAGES_DIR if directory is None else directory
    tmp = directory / (INDEX + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, directory / INDEX)


def present(ref: str) -> bool:
    return subprocess.run([DOCKER, "image", "inspect", ref], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def waiting(doc: dict, directory: Path | None = None) -> dict[str, dict]:
    """The images whose archive is still here."""
    directory = IMAGES_DIR if directory is None else directory
    return {ref: e for ref, e in doc["images"].items()
            if isinstance(e, dict) and e.get("file") and (directory / str(e["file"])).is_file()}


def plan(doc: dict, wanted: list[str] | None, directory: Path | None = None) -> list[str]:
    """Which images to load: the wanted ones (all when None) that have an archive here, in a stable order."""
    directory = IMAGES_DIR if directory is None else directory
    have = waiting(doc, directory)
    refs = sorted(have) if wanted is None else [r for r in dict.fromkeys(wanted) if r in have]
    return refs


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_one(ref: str, entry: dict, directory: Path | None = None) -> bool:
    """docker load the archive (zstd: Docker reads it as it is); the archive goes once Docker has the image."""
    directory = IMAGES_DIR if directory is None else directory
    path = directory / str(entry["file"])
    if present(ref):
        path.unlink(missing_ok=True)
        return True
    size = entry.get("bytes") or (path.stat().st_size if path.exists() else 0)
    if entry.get("sha256") and sha256(path) != entry["sha256"]:
        # A damaged copy (a bad USB stick) never loads: drop it, so Setup leaves this image to Docker's pull.
        say(f"! {ref}: its archive on this server is damaged; Docker downloads the image instead when it has internet")
        path.unlink(missing_ok=True)
        entry["damaged"] = True
        return False
    say(f"» Loading {ref} from the install image ({size / 1e6:.0f} MB, no internet needed)")
    rc = subprocess.run([DOCKER, "load", "-q", "-i", str(path)]).returncode
    if rc != 0 or not present(ref):
        say(f"! {ref} could not be loaded (exit {rc}); Docker downloads it instead when it has internet")
        return False
    path.unlink(missing_ok=True)
    return True


def load(wanted: list[str] | None, directory: Path | None = None) -> int:
    directory = IMAGES_DIR if directory is None else directory
    doc = read_index(directory)
    refs = plan(doc, wanted, directory)
    if not refs:
        return 0
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # a load already running (start-up) finishes first
        doc = read_index(directory)
        failed = 0
        for ref in plan(doc, refs, directory):
            if load_one(ref, doc["images"][ref], directory):
                doc["images"][ref]["loaded"] = True
            else:
                failed += 1
        try:
            write_index(doc, directory)
        except OSError:
            pass
    return 1 if failed else 0


def status(directory: Path | None = None) -> dict:
    directory = IMAGES_DIR if directory is None else directory
    doc = read_index(directory)
    left = waiting(doc, directory)
    return {
        "waiting": sorted(left),
        "waiting_bytes": sum(int(e.get("bytes") or 0) for e in left.values()),
        "loaded": sorted(r for r, e in doc["images"].items() if isinstance(e, dict) and e.get("loaded")),
    }


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "status":
        print(json.dumps(status()))
        return 0
    if argv[0] == "load":
        rest = argv[1:]
        return load(None if rest == ["--all"] or not rest else [r for r in rest if r != "--all"])
    print(f"unknown command: {argv[0]}", file=sys.stderr)
    return 2

