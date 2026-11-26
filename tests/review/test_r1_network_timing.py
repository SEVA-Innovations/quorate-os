"""R1-004 fixed: a network (or firewall) change's undo countdown starts when the whole apply is over, the undo never
runs beside an apply (it postpones itself while the setup lock is taken), and an undo says so in the module's
state and puts its saved choices back. python3 -m pytest tests/review/test_r1_network_timing.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from netcommon import CHECKPOINT, action, apply, net_server  # noqa: E402

from quorate.modules import _safechange  # noqa: E402

STATIC = {"mode": "static", "interface": "eno1", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
          "dns_servers": ["192.168.1.1"]}


def pending(tmp_path, module="network"):
    p = tmp_path / f"var/lib/quorate/pending/{module}.json"
    return json.loads(p.read_text()) if p.exists() else None


def test_the_countdown_starts_after_the_last_module(tmp_path, monkeypatch):
    ctx = net_server(tmp_path, peers=["192.168.1.23:9090"])
    seen = {}
    real = _safechange.arm_waiting

    def spy(c):
        seen["state"] = dict(pending(tmp_path) or {})
        seen["applied"] = {m: bool(c.store.state(m).get("applied_at")) for m in ("network", "firewall", "apps")
                           if c.store.state(m)}
        seen["commands"] = len(c.runner.commands)
        return real(c)

    monkeypatch.setattr(_safechange, "arm_waiting", spy)
    assert apply(ctx, stacks={}, network=STATIC, firewall={"enabled": True})
    assert seen["state"]["after_setup"] is True                   # waiting for the end of the apply
    assert all(seen["applied"].values()), seen["applied"]          # every module ran before the countdown began
    after = ctx.runner.commands[seen["commands"]:]
    assert any("--unit=quorate-revert-network" in c and "--on-active=180s" in c for c in after), after
    assert any("CheckpointAdjustRollbackTimeout" in c and "240" in c for c in after), after
    state = pending(tmp_path)
    assert state["after_setup"] is False
    out = action(ctx, "network", "confirm")
    assert out["ok"] and pending(tmp_path) is None


def test_while_waiting_the_page_shows_the_full_time(tmp_path):
    ctx = net_server(tmp_path)
    ctx.set_applying(True)
    safe = _safechange.SafeChange(ctx, "network")
    got = safe.begin(["/etc/hostname"], reason="Network: a new address", timeout=180, nm=False, now=1000)
    assert got["after_setup"] and got["seconds_left"] == 180
    assert safe.pending(now=5000)["seconds_left"] == 180          # however long the setup takes
    ctx.set_applying(False)
    armed = safe.arm(now=6000)
    assert armed["seconds_left"] == 180 and armed["deadline"] == 6180 and not armed.get("after_setup")


def test_the_undo_waits_for_a_running_apply(tmp_path):
    ctx = net_server(tmp_path, peers=["192.168.1.23:9090"])
    assert apply(ctx, stacks={}, network=STATIC, firewall={"enabled": True})
    before = len(ctx.runner.commands)
    lock = _safechange._try_setup_lock(ctx)                      # another apply holds the setup lock
    try:
        out = action(ctx, "network", "revert")
    finally:
        _safechange._release(lock)
    assert out.get("postponed") and pending(tmp_path), out
    later = ctx.runner.commands[before:]
    assert any("--on-active=60s" in c for c in later) and not any("CheckpointRollback " in c for c in later)
    assert any(f"CheckpointAdjustRollbackTimeout ou {CHECKPOINT} 120" in c for c in later), later
    out = action(ctx, "network", "revert")                       # the apply is over: now it is undone
    assert out["ok"] and not out.get("postponed") and pending(tmp_path) is None
    state = ctx.store.state("network")
    assert state["ok"] is False and "Not kept" in state["error"] and state.get("undone_at")
    assert ctx.store.config("network").get("mode") != "static"   # the saved choices follow the machine again
    # the firewall module's own work is still there
    assert sorted(p.name for p in (tmp_path / "etc/firewalld/zones").glob("quorate-*.xml"))


def test_an_apply_that_died_is_still_undone(tmp_path):
    """The fallback timer: the change was begun inside an apply that never reached its end."""
    ctx = net_server(tmp_path)
    ctx.set_applying(True)
    safe = _safechange.SafeChange(ctx, "network")
    (tmp_path / "etc/quorate").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/quorate/x.conf").write_text("old\n")
    safe.begin(["/etc/quorate/x.conf"], reason="Network: a new address", timeout=180, nm=False)
    (tmp_path / "etc/quorate/x.conf").write_text("new\n")
    ctx.set_applying(False)                                      # the process is gone; the lock is free
    out = action(ctx, "network", "revert")
    assert out["ok"] and (tmp_path / "etc/quorate/x.conf").read_text() == "old\n"
