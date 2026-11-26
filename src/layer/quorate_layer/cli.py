"""quorate-layer: the command (see the package docstring). Exit 0 when done, 1 when something failed (the problem
is the last "!" line), 2 for a wrong command line."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from quorate_layer import __version__, layer
from quorate_layer.host import Host, LayerError


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="quorate-layer", description="Quorate on top of DGX OS 7 (Ubuntu 24.04): the "
                                "Control Center, the setup engine and the gateway, without wiping anything.")
    p.add_argument("--version", action="version", version=f"quorate-layer {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    i = sub.add_parser("install", help="install or repair the layer")
    i.add_argument("--edition", required=True, choices=sorted(layer.EDITIONS))
    i.add_argument("--yes", action="store_true", help="do not ask before changing anything")
    i.add_argument("--dry-run", action="store_true", help="look at everything, change nothing, say what would change")
    i.add_argument("--adopt-cipher", action="store_true", default=None,
                   help="insist on moving the existing CIPHER behind Quorate's gateway (the default when one is "
                        "there and answers): an error when there is none")
    i.add_argument("--keep-cipher-port", action="store_true",
                   help="leave an existing CIPHER exactly as it is, on its own ports (by default the layer moves it "
                        "behind the gateway, 127.0.0.1:8190, with a copy of its settings and automatic rollback)")
    i.add_argument("--cipher-dir", help="the CIPHER kit's folder, when it is not found by itself")
    s = sub.add_parser("status", help="what is installed and running")
    s.add_argument("--json", action="store_true")
    u = sub.add_parser("uninstall", help="take the layer off (CIPHER back on its own ports when it was adopted)")
    u.add_argument("--yes", action="store_true")
    u.add_argument("--dry-run", action="store_true")
    u.add_argument("--remove-packages", action="store_true", help="also remove the packages the layer installed")
    u.add_argument("--purge", action="store_true",
                   help="also delete Quorate's data: /etc/quorate (secrets, certificates), /var/lib/quorate")
    return p


def ask(question: str) -> bool:
    if not sys.stdin.isatty():
        print(f"! {question} Not asked (no terminal): add --yes.", flush=True)
        return False
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def main(argv: list[str], host: Host | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    dry = bool(getattr(args, "dry_run", False))
    host = host or Host(dry_run=dry)
    host.dry_run = host.dry_run or dry
    try:
        if args.command == "install":
            return layer.install(host, args.edition, yes=args.yes, adopt_cipher=args.adopt_cipher,
                                 keep_cipher_port=args.keep_cipher_port, cipher_dir=args.cipher_dir, confirm=ask)
        if args.command == "status":
            data: Any = layer.status(host)
            if args.json:
                print(layer.dumps(data))
            else:
                layer.print_status(host, data)
            return 0
        if args.command == "uninstall":
            return layer.uninstall(host, yes=args.yes, remove_packages=args.remove_packages, purge=args.purge,
                                   confirm=ask)
    except LayerError as exc:
        host.warn(str(exc))
        return 1
    return 2
