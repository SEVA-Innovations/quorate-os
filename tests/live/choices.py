#!/usr/bin/env python3
"""The apply request tests/live/run.sh sends to `quorate-setup apply --only ...`: what a person would choose in the
Control Center for the modules that need no Docker (the live container has none).

  choices.py fedora|el            the real apply (system, gateway, firewall, network names/DNS, compliance on EL)
  choices.py fedora|el identity   the identity module alone (applied in a dry run: its stacks need Docker)
Test values only (example names, no real addresses or accounts)."""
import json
import sys

base = sys.argv[1]
which = sys.argv[2] if len(sys.argv) > 2 else "real"
dod = base == "el"
domain = "quorate.internal" if dod else "quorate.home.arpa"

if which == "identity":
    modules = {"identity": {"enabled": True, "admin_email": "admin@example.org",
                            "mfa": "admins" if dod else "off"}}
else:
    modules = {
        "system": {"hostname": "quorate", "timezone": "UTC"},
        "gateway": {"enabled": True, "domain": domain},
        # Names only: keep the address the container has. DOD answers names with unbound on the host; the consumer
        # resolver is AdGuard Home in a container, so only the names (no DNS service) here.
        "network": {"enabled": True, "mode": "keep", "dns": dod,
                    "extra_records": [{"name": "printer", "address": "192.0.2.10"}]},
        "firewall": {"enabled": True, "profile": "nist" if dod else "home", "management": "lan"},
    }
    if not dod:
        modules["network"]["adblock"] = False
    if dod:
        # fapolicyd: the module's default (enforce on DOD since wave 3)
        modules["compliance"] = {"level": "CUI", "notice": "cui", "baseline": "auto", "scan_schedule": "weekly"}
print(json.dumps({"user": "quorate-test", "modules": modules}, indent=2))
