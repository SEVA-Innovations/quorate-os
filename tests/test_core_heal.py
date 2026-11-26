"""Quorate Heal with the modules' health checks, and /run/quorate/summary.json (blueprint 3.8a)."""
from __future__ import annotations

import json
import stat

from coretools import request, server
from quorate import heal
from quorate.engine import Engine
from quorate.errors import SetupError
from quorate.module import Module

SUMMARY_KEYS = {"schema", "quorate", "generated_at", "edition", "edition_name", "is_dod", "hostname", "domain",
                "setup_done", "health", "services", "modules", "updates", "ai", "classification", "urls", "public"}


class Watched(Module):
    id, title = "watched", "Watched"

    def __init__(self, ok=True):
        self.ok, self.maintained = ok, 0

    def health(self, ctx):
        return {"ok": self.ok, "detail": "" if self.ok else "down",
                "services": [{"name": "Thing", "ok": self.ok, "unit": "thing.service"}],
                "public": {"level": 3, "urls": {"thing": "https://thing.quorate.home.arpa"}}}

    def maintain(self, ctx):
        self.maintained += 1
        raise SetupError("the renewal needs the internet")


def healthy_docker(ctx):
    ctx.runner.on("systemctl", "is-enabled", stdout="enabled\n")
    ctx.runner.on("systemctl", "is-active", stdout="active\n")
    ctx.runner.on("ping", rc=0)
    ctx.runner.on("tailscale", "status", stdout=json.dumps({"BackendState": "Running"}))
    ctx.runner.on("docker", "ps", stdout=json.dumps({"Names": "plex", "State": "running", "Status": "Up 2 hours",
                                                      "Labels": "com.docker.compose.project=media"}) + "\n")


def applied(ctx, module):
    engine = Engine(ctx, [module])
    assert engine.apply({})
    return Engine(ctx, [module])


def test_the_summary_is_public_and_complete(tmp_path):
    ctx = server(tmp_path)
    healthy_docker(ctx)
    module = Watched()
    summary = heal.Heal(ctx, now=1000.0).run(applied(ctx, module))
    path = tmp_path / "run/quorate/summary.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert json.loads(path.read_text()) == summary and set(summary) == SUMMARY_KEYS
    assert summary["health"] == "ok" and summary["edition_name"] == "Quorate Server"
    assert summary["modules"]["watched"] == {"ok": True, "detail": ""}
    assert summary["public"] == {"watched": {"level": 3, "urls": {"thing": "https://thing.quorate.home.arpa"}}}
    assert summary["classification"] is None
    assert summary["urls"] == {"thing": "https://thing.quorate.home.arpa"}      # every module's public urls
    names = [s["name"] for s in summary["services"]]
    assert "Docker" in names and "Apps" in names and "Thing" in names


def test_a_failed_unit_is_restarted_at_most_three_times_an_hour(tmp_path):
    ctx = server(tmp_path)
    healthy_docker(ctx)
    module = Watched(ok=False)
    engine = applied(ctx, module)
    for minute in range(0, 20, 2):
        summary = heal.Heal(ctx, now=10_000.0 + minute * 60).run(engine)
    restarts = [c for c in ctx.runner.commands if c == "systemctl restart thing.service"]
    assert len(restarts) == heal.UNIT_LIMIT
    assert summary["health"] == "degraded" and "restarting it" in (tmp_path / "var/log/quorate/heal.log").read_text()


def test_summary_only_changes_nothing(tmp_path):
    ctx = server(tmp_path)
    ctx.runner.on("systemctl", "is-enabled", stdout="enabled\n")
    ctx.runner.on("systemctl", "is-active", stdout="failed\n")          # Docker down
    engine = applied(ctx, Watched(ok=False))
    summary = heal.Heal(ctx, now=5.0, act=False).run(engine)
    assert summary["health"] == "failing"
    assert not any("restart" in c for c in ctx.runner.commands)
    assert not (tmp_path / "var/lib/quorate/heal.json").exists()


def test_upkeep_runs_once_a_day_and_its_problems_are_logged(tmp_path):
    ctx = server(tmp_path)
    healthy_docker(ctx)
    module = Watched()
    engine = applied(ctx, module)
    heal.Heal(ctx, now=100_000.0).run(engine)
    heal.Heal(ctx, now=100_120.0).run(engine)
    assert module.maintained == 1
    heal.Heal(ctx, now=100_000.0 + heal.MAINTAIN_EVERY + 1).run(engine)
    assert module.maintained == 2
    assert "Watched: the renewal needs the internet" in (tmp_path / "var/log/quorate/heal.log").read_text()


def test_heal_with_the_real_modules_after_a_setup(tmp_path):
    ctx = server(tmp_path)
    assert Engine(ctx).apply(request(share={"enabled": True, "password": "a-share-pw"}))
    healthy_docker(ctx)
    ctx.runner.on("dnf", "-q", "-C", "check-update", rc=100, stdout="kernel.x86_64  6.18.1-200.fc45  updates\n"
                                                                   "openssl.x86_64  3.5.4-1.fc45  updates\n")
    (tmp_path / "etc/quorate/classification.json").write_text('{"level": "cui"}\n')
    summary = heal.Heal(ctx, now=50.0).run()
    assert summary["setup_done"] and summary["updates"]["pending"] == 2 and summary["updates"]["os"] == "security"
    assert summary["classification"] == "CUI" and summary["public"]["gateway"]["domain"] == "quorate.home.arpa"
    assert {"share", "gateway", "updates", "stacks"} <= set(summary["modules"])
    text = json.dumps(summary)
    assert "a-share-pw" not in text and "PASSWORD" not in text.upper().replace("PASSWORD_", "")


def test_the_command_line(tmp_path, capsys):
    ctx = server(tmp_path)
    assert heal.main(["--summary-only"], ctx=ctx) == 0
    assert json.loads((tmp_path / "run/quorate/summary.json").read_text())["edition"] == "consumer-server"


def test_containers_labelled_for_their_own_module_are_left_to_it(tmp_path):
    """CIPHER's containers carry com.quorate.heal=cipher: its module (and CIPHER's self-repair) heals them, so Heal
    never restarts one, e.g. in the middle of a CIPHER update."""
    ctx = server(tmp_path)
    healthy_docker(ctx)
    rows = [{"Names": "cipher-api", "State": "running", "Status": "Up 1 hour (unhealthy)",
             "Labels": "com.docker.compose.project=cipher,com.quorate.heal=cipher"},
            {"Names": "sonarr", "State": "running", "Status": "Up 1 hour (unhealthy)",
             "Labels": "com.docker.compose.project=arr"}]
    ctx.runner.on("docker", "ps", stdout="".join(json.dumps(r) + "\n" for r in rows))
    engine = applied(ctx, Watched())
    heal.Heal(ctx, now=1000.0).run(engine)
    summary = heal.Heal(ctx, now=1200.0).run(engine)                 # unhealthy for two checks in a row
    restarts = [c for c in ctx.runner.commands if c.startswith("docker restart")]
    assert restarts == ["docker restart -t 30 sonarr"]
    apps = next(s for s in summary["services"] if s["name"] == "Apps")
    assert "sonarr" in apps["detail"] and "cipher" not in apps["detail"]
    assert heal.own_healer(rows[0]) == "cipher" and heal.own_healer(rows[1]) is None
