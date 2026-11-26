"""R1 review: the network change's undo timer starts at the network module (order 35), but the first-run wizard
asks "Keep?" only after the whole apply (R1-004). When the timer fires, the revert also deletes the firewall
module's new zone files from that same apply and puts firewalld.conf back. Fixed by F1 (the xfail marker is gone)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from netcommon import action, apply, net_server  # noqa: E402

STATIC = {"mode": "static", "interface": "eno1", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
          "dns_servers": ["192.168.1.1"]}


def test_the_network_undo_leaves_the_firewall_modules_work_alone(tmp_path):
    ctx = net_server(tmp_path, peers=["192.168.1.23:9090"])
    assert apply(ctx, stacks={}, network=STATIC, firewall={"enabled": True})
    zones = sorted(p.name for p in (tmp_path / "etc/firewalld/zones").glob("quorate-*.xml"))
    assert zones, "the firewall module wrote its zones"
    conf_after = (tmp_path / "etc/firewalld/firewalld.conf").read_text()
    # 180 s after the network module began, the transient timer runs this (the wizard is still applying the rest)
    action(ctx, "network", "revert")
    left = sorted(p.name for p in (tmp_path / "etc/firewalld/zones").glob("quorate-*.xml"))
    assert left == zones, f"the firewall zones were deleted by the network undo: {zones} -> {left}"
    assert (tmp_path / "etc/firewalld/firewalld.conf").read_text() == conf_after
