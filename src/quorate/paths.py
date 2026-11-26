"""Where Quorate keeps things on the installed system. Always reach them through ctx.path() in modules, so the
dry-run root of the tests is used instead of the real one."""

from __future__ import annotations

import os
from pathlib import Path

ETC = "/etc/quorate"
EDITION_FILE = "/etc/quorate/edition"
SETUP_JSON = "/etc/quorate/setup.json"            # every module's saved choices (never passwords), 0600
SECRETS_DIR = "/etc/quorate/secrets"              # root-only, one file per secret, 0600
ROUTES_JSON = "/etc/quorate/routes.json"          # the gateway's routes (S1's DNS serves a record for each)
OIDC_JSON = "/etc/quorate/oidc-clients.json"      # OIDC clients apps asked for (S2 provisions them)
CLASSIFICATION_FILE = "/etc/quorate/classification.json"   # DOD banner: {"level": "CUI"|"UNCLASSIFIED", "text", "bottom"} (U3)
CA_DIR = "/etc/quorate/ca"                        # the internal CA's private key (0700)
PKI_DIR = "/etc/pki/quorate"                      # public CA certificate (0755) and tls/ for the server certs
STATE_DIR = "/var/lib/quorate"
LOG_DIR = "/var/log/quorate"
RUN_DIR = "/run/quorate"
SUMMARY_JSON = "/run/quorate/summary.json"        # public (0644), written by Quorate Heal
SETUP_LOCK = "/run/quorate/setup.lock"
SETUP_LOG = "/var/log/quorate/setup.log"
STACKS_DIR = "/srv/stacks"
APPDATA = "/srv/appdata"
LIBEXEC = "/usr/libexec/quorate"
SHARE = "/usr/share/quorate"
INSTALLED_STACKS = "/usr/share/quorate/stacks"
IMAGES_DIR = "/var/lib/quorate/images"


def stack_sources() -> Path:
    """The stack templates: $QUORATE_STACKS_SRC, the repository's src/stacks when run from a checkout, else the
    installed /usr/share/quorate/stacks."""
    env = os.environ.get("QUORATE_STACKS_SRC")
    if env:
        return Path(env)
    checkout = Path(__file__).resolve().parents[1] / "stacks"
    if checkout.is_dir() and (checkout.parent / "quorate").is_dir():
        return checkout
    return Path(INSTALLED_STACKS)
