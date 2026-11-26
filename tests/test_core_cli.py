"""The quorate-setup command contract (blueprint 3.4): status, schema, apply, action, and Quorate 1's commands."""
from __future__ import annotations

import io
import json
import subprocess
import sys

import pytest

from coretools import ROOT, request, server
from quorate import cli

SETUP = ROOT / "src/libexec/quorate-setup"
MARKERS = ("» ", "! ", "· ")


def run(ctx, *argv, stdin=""):
    out = io.StringIO()
    rc = cli.main(list(argv), ctx=ctx, stdin=io.StringIO(stdin), stdout=out)
    return rc, out.getvalue()


def test_status_is_one_json_object(tmp_path):
    rc, out = run(server(tmp_path), "status")
    data = json.loads(out)
    assert rc == 0 and out.count("\n") == 1
    for key in ("version", "edition", "base", "arch", "hardware", "done", "modules", "state", "domain"):
        assert key in data, key
    assert data["version"] == (ROOT / "VERSION").read_text().strip()
    assert data["done"] is False and data["modules"]["stacks"]["stacks"]["core"]["required"] is True
    for key in ("disks", "gpus", "tailscale", "stacks", "stack_states", "config", "lan", "heal_log"):
        assert key in data, f"Quorate 1 page key {key}"


@pytest.mark.parametrize("edition,present,absent", [
    ("consumer-server", {"share", "stacks", "gateway", "remote-access"}, set()),
    ("dod-server", {"stacks", "gateway", "updates"}, {"share"}),
])
def test_schema_is_per_edition(tmp_path, edition, present, absent):
    rc, out = run(server(tmp_path, edition), "schema")
    data = json.loads(out)
    ids = {m["id"] for m in data["modules"]}
    assert rc == 0 and present <= ids and not (absent & ids)
    assert data["groups"][0] == "Basics" and data["edition"] == edition
    ra = next(m for m in data["modules"] if m["id"] == "remote-access")
    assert ra["default_enabled"] is (edition == "consumer-server") and ra["enabled"] is (edition == "consumer-server")
    stacks = next(m for m in data["modules"] if m["id"] == "stacks")
    keys = {f["key"] for f in stacks["fields"]}
    assert "media" not in keys and "core" in keys                    # media, arr, games: S5's apps module
    apps = [m for m in data["modules"] if m["id"] == "apps"]
    assert bool(apps and "media" in {f["key"] for f in apps[0]["fields"]}) is (edition == "consumer-server")


def test_apply_streams_lines_and_ends_with_done(tmp_path):
    rc, out = run(server(tmp_path), "apply", stdin=json.dumps(request()))
    lines = out.splitlines()
    assert rc == 0 and lines[-1] == "DONE"
    assert all(line.startswith(MARKERS) for line in lines[:-1]), [x for x in lines if not x.startswith(MARKERS)]


def test_apply_failed_ends_with_failed(tmp_path):
    rc, out = run(server(tmp_path), "apply", stdin=json.dumps(request(storage={"apps_disk": "GONE"})))
    assert rc == 1 and out.splitlines()[-1] == "FAILED" and "! Drives: The disk chosen for apps" in out


def test_apply_only(tmp_path):
    ctx = server(tmp_path)
    rc, out = run(ctx, "apply", "--only", "system", stdin=json.dumps(request(system={"hostname": "box"})))
    assert rc == 0 and "» This server" in out and "» Apps" not in out
    assert not (tmp_path / "var/lib/quorate/setup-done").exists()        # a partial apply is not the setup


def test_apply_only_part_by_part_finishes_the_setup_when_everything_is_set_up(tmp_path):
    ctx = server(tmp_path)
    from quorate.engine import Engine
    ids = [m.id for m in Engine(ctx).modules if Engine(ctx).enabled(m)]
    rc, out = run(ctx, "apply", "--only", ",".join(ids[:3]), stdin=json.dumps(request()))
    assert rc == 0 and not (tmp_path / "var/lib/quorate/setup-done").exists()
    rc, out = run(ctx, "apply", "--only", ",".join(ids[3:]), stdin=json.dumps(request()))
    assert rc == 0, out
    assert (tmp_path / "var/lib/quorate/setup-done").exists()            # every part that is on is now set up


def test_a_detached_apply_keeps_its_lines_and_can_be_followed_again(tmp_path):
    ctx = server(tmp_path)
    rc, out = run(ctx, "apply", "--detach", stdin=json.dumps(request(system={"hostname": "box"})))
    lines = out.splitlines()
    assert rc == 0 and lines[-1] == "DONE" and "» This server" in out
    log = tmp_path / "run/quorate/apply/output.log"
    assert oct(log.stat().st_mode & 0o777) == "0o600" and not (tmp_path / "run/quorate/apply/request.json").exists()
    rc, again = run(ctx, "apply", "--follow")                         # a reload of the page: the same lines
    assert rc == 0 and again.splitlines() == lines
    rc, tail = run(ctx, "apply", "--follow", "--offset", str(len(lines) - 1))
    assert tail.splitlines() == ["DONE"]
    status = json.loads(run(ctx, "status")[1])
    assert status["apply"]["state"] == "done" and status["apply"]["unit"].startswith("quorate-setup-apply-")
    assert (tmp_path / "var/lib/quorate/setup-done").exists()


def test_a_detached_apply_runs_as_its_own_unit(tmp_path):
    """On a real machine: systemd-run starts `quorate-setup apply --request-file`, which takes (and deletes) the
    request; following waits for the last line."""
    from quorate import detach
    ctx = server(tmp_path)
    ctx.runner.dry_run = False                                         # behave as on a real machine
    ctx.dry_run = False
    calls = []

    def systemd_run(cmd, _input):
        calls.append(cmd)
        child = server(tmp_path)
        req = cmd.index("--request-file")
        rc, out = run(child, "apply", "--request-file", cmd[req + 1])
        log = tmp_path / "run/quorate/apply/output.log"
        log.write_text(log.read_text() + out)
        return 0, "", ""
    ctx.runner.on("systemd-run", reply=systemd_run)
    rc, out = run(ctx, "apply", "--detach", "--only", "system", stdin=json.dumps(request(system={"hostname": "box"})))
    assert rc == 0 and out.splitlines()[-1] == "DONE", out
    cmd = calls[0]
    assert cmd[1].startswith("--unit=quorate-setup-apply-") and "--collect" in cmd
    assert cmd[-4:-2] == ["--request-file", detach.REQUEST] and cmd[-2:] == ["--only", "system"]
    assert not (tmp_path / "run/quorate/apply/request.json").exists()  # the secrets in it do not stay
    with pytest.raises(Exception):
        detach.take_request(ctx, "/tmp/other.json")


def test_bad_input(tmp_path):
    rc, out = run(server(tmp_path), "apply", stdin="{not json")
    assert rc == 1 and out.splitlines()[-1] == "FAILED" and "not JSON" in out
    rc, out = run(server(tmp_path), "action", "gateway", "nope")
    assert rc == 1 and "no action" in json.loads(out)["error"]
    rc, out = run(server(tmp_path), "frobnicate")
    assert rc == 2


def test_a_quorate1_request_still_works(tmp_path):
    q1 = {"user": "admin", "hostname": "My Server", "timezone": "UTC", "apps_disk": "", "media": [],
          "stacks": ["core", "media"], "plex_claim": "", "rom_library": "", "minecraft_eula": False,
          "valheim_password": "", "palworld_password": "", "share": {"enabled": False, "password": ""},
          "tailscale": {"enabled": True, "routes": True, "exit_node": False, "ssh": False}, "quiet_fans": False}
    ctx = server(tmp_path)
    rc, out = run(ctx, "apply", stdin=json.dumps(q1))
    assert rc == 0, out
    assert "hostnamectl set-hostname my-server" in ctx.runner.commands
    assert (tmp_path / "srv/stacks/media").is_dir() and not (tmp_path / "srv/stacks/arr").exists()
    status = json.loads(run(server(tmp_path, mounted=True), "status")[1])
    assert status["config"]["stacks"] == ["core", "media"] and status["config"]["tailscale"]["enabled"] is True


def test_quorate1_commands(tmp_path):
    ctx = server(tmp_path)
    ctx.runner.on("tailscale", "status", stdout=json.dumps({"BackendState": "Running"}))
    rc, out = run(ctx, "tailscale-login", stdin="{}")
    assert rc == 0 and json.loads(out) == {"state": "Running", "auth_url": ""}
    rc, out = run(server(tmp_path), "nvidia-install")
    assert rc == 1 and out.splitlines()[-2:] == ["! No NVIDIA GPU found in this server.", "FAILED"]
    rc, out = run(server(tmp_path), "stack", "up", "nope")
    assert rc == 1 and "FAILED" in out
    rc, out = run(server(tmp_path), "stack", "up", "core")
    assert rc == 1 and "not set up yet" in out
    ctx = server(tmp_path)
    ctx.stacks.install("core")
    rc, out = run(ctx, "stack", "down", "core")
    assert rc == 0 and any(c.endswith("compose.override.yaml down") for c in ctx.runner.commands)


def test_the_executable_runs_from_the_checkout_in_a_dry_run(tmp_path):
    for args in (["status"], ["schema"]):
        proc = subprocess.run([sys.executable, str(SETUP), "--dry-run", "--root", str(tmp_path), *args],
                              capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr
        json.loads(proc.stdout)
    proc = subprocess.run([sys.executable, str(SETUP), "--dry-run", "--root", str(tmp_path), "--edition", "dod-desktop",
                           "apply"], input=json.dumps({"user": "admin", "modules": {}}), capture_output=True, text=True,
                          timeout=120)
    assert proc.returncode == 0 and proc.stdout.splitlines()[-1] == "DONE", proc.stdout + proc.stderr
    proc = subprocess.run([sys.executable, str(SETUP), "--root", "/tmp", "status"], capture_output=True, text=True)
    assert proc.returncode == 1 and "only go with --dry-run" in proc.stdout


def test_the_quorate1_page_test_can_still_read_the_stacks():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("qs_page", str(SETUP))
    spec = importlib.util.spec_from_loader("qs_page", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    table = module.STACKS
    assert table["media"]["services"][0][:4] == ("Plex", 32400, "http", "/web")
    assert table["core"]["required"] is True


def test_a_bug_is_one_line_not_a_traceback(tmp_path, monkeypatch):
    from quorate import engine
    monkeypatch.setattr(engine.Engine, "status", lambda self: 1 / 0)
    rc, out = run(server(tmp_path), "status")
    assert rc == 1 and "ZeroDivisionError" in json.loads(out)["error"]
    assert "Traceback" in (tmp_path / "var/log/quorate/setup.log").read_text()
