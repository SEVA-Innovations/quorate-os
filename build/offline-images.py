#!/usr/bin/python3
"""Quorate - which container images an offline installer carries, and where the build fetches each one.

  offline-images.py src/stacks                       every stack's images (Quorate 1 behaviour)
  offline-images.py src/stacks --stacks core,media --edition consumer-server --arch aarch64
        the images of these stacks for that edition and architecture

One line per image: <ref> TAB <fetch from> TAB <archive file name>.

Which stacks: the edition's fragments name them (`stacks:`). A stack's stack.json (blueprint 3.5) narrows that:
`editions` and `arch` lists (a stack not for this edition/arch is left out) and `offline: false` (never on the
image). Without stack.json the stack's compose.yaml is all there is. The game servers are never carried (they
download their game from Steam or Mojang when they start, so they need the internet anyway, and they are off by
default). QUORATE_DOCKERHUB_MIRROR=mirror.gcr.io fetches Docker Hub's images from a mirror (Docker Hub limits
anonymous pulls); the archive keeps the name the stack uses, so Docker finds it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

SKIP_STACKS = {"game-servers"}
IMAGE_LINE = re.compile(r"^\s*image:\s*[\"']?([^\s\"'#]+)", re.M)
DOCKER_ARCH = {"x86_64": "amd64", "aarch64": "arm64"}


def compose_images(compose: Path) -> list[str]:
    return list(dict.fromkeys(IMAGE_LINE.findall(compose.read_text())))


def images(stacks_dir: Path, skip: set[str] = SKIP_STACKS) -> list[str]:
    """Every image of every stack in stacks_dir, except the skipped stacks."""
    refs: list[str] = []
    for compose in sorted(stacks_dir.glob("*/compose.yaml")):
        if compose.parent.name in skip:
            continue
        refs += compose_images(compose)
    return list(dict.fromkeys(refs))


def stack_meta(stack_dir: Path) -> dict:
    path = stack_dir / "stack.json"
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text())
    except ValueError as exc:
        raise SystemExit(f"offline-images: {path}: {exc}")
    return doc if isinstance(doc, dict) else {}


def stack_wanted(stack_dir: Path, edition: str | None, arch: str | None) -> tuple[bool, str]:
    """Whether a stack's images go on this edition's offline image for this architecture, and why not."""
    if stack_dir.name in SKIP_STACKS:
        return False, "never on the image (downloads its game when it starts)"
    meta = stack_meta(stack_dir)
    if meta.get("offline") is False:
        return False, "stack.json: offline false"
    if edition and meta.get("editions") and edition not in meta["editions"]:
        return False, f"stack.json: not for {edition}"
    if arch and meta.get("arch") and arch not in meta["arch"]:
        return False, f"stack.json: not built for {arch}"
    return True, ""


def select(stacks_dir: Path, stacks: list[str], edition: str | None = None, arch: str | None = None,
           allow_missing: bool = False) -> tuple[list[str], list[tuple[str, str]]]:
    """(stacks whose images go on the image, [(stack, why it is left out)])."""
    chosen, left = [], []
    for name in stacks:
        directory = stacks_dir / name
        if not (directory / "compose.yaml").is_file():
            if allow_missing:
                left.append((name, "no src/stacks/<id>/compose.yaml yet"))
                continue
            raise SystemExit(f"offline-images: stack {name!r} has no {directory}/compose.yaml")
        ok, why = stack_wanted(directory, edition, arch)
        if ok:
            chosen.append(name)
        else:
            left.append((name, why))
    return chosen, left


def is_docker_hub(ref: str) -> bool:
    first = ref.split("/", 1)[0]
    return "/" not in ref or not ("." in first or ":" in first or first == "localhost")


def fetch_from(ref: str, mirror: str = "") -> str:
    if mirror and is_docker_hub(ref):
        path = ref if "/" in ref else f"library/{ref}"
        return f"{mirror.rstrip('/')}/{path}"
    return ref


def archive_name(ref: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", ref) + ".tar.zst"


def plan(stacks_dir: Path, stacks: list[str], edition: str | None, arch: str | None, mirror: str = "",
         allow_missing: bool = False) -> list[tuple[str, str, str]]:
    chosen, _ = select(stacks_dir, stacks, edition, arch, allow_missing)
    refs: list[str] = []
    for name in chosen:
        refs += compose_images(stacks_dir / name / "compose.yaml")
    return [(ref, fetch_from(ref, mirror), archive_name(ref)) for ref in dict.fromkeys(refs)]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="offline-images.py")
    ap.add_argument("stacks_dir")
    ap.add_argument("--stacks", help="comma-separated stack ids (default: every stack)")
    ap.add_argument("--edition")
    ap.add_argument("--arch")
    ap.add_argument("--allow-missing", action="store_true")
    args = ap.parse_args(argv[1:])
    mirror = os.environ.get("QUORATE_DOCKERHUB_MIRROR", "")
    stacks_dir = Path(args.stacks_dir)
    if args.stacks is None:
        for ref in images(stacks_dir):
            print(f"{ref}\t{fetch_from(ref, mirror)}\t{archive_name(ref)}")
        return 0
    names = [s for s in args.stacks.split(",") if s]
    for ref, src, file in plan(stacks_dir, names, args.edition, args.arch, mirror, args.allow_missing):
        print(f"{ref}\t{src}\t{file}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
