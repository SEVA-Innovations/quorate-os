#!/usr/bin/python3
"""The data behind U6's final screenshots (tests/ui/final_shots.py): one lived-in Quorate per edition, made by the
real engine and the real modules (wave 3), so every page is drawn from what the backend really says.

  base status   quorate-setup status of a set-up machine: the target hardware detected from sample files, drivers
                installed, every module applied with its defaults (plus the apps a household uses), every stack's
                containers running (tests/ui/real_machine.py; a dry run, nothing on this machine is touched)
  overlays      the richer samples each area made from its own real modules: AI models, keys and a download
                (tests/ui/ai/make-fixtures.py), apps and CIPHER (tests/ui/apps_fixture.py), network, firewall,
                remote access and devices (tests/ui/network_samples.py), AI drivers and AI devices
                (tests/ui/ai_hardware_fixtures.py, served by harness/ai-hardware-cockpit.js), the compliance matrix
                (tests/ui/s4/make-fixtures.py); people, device passwords and logins come from tests/ui/identity-fake.js
  schema        quorate-setup schema of the same machine (for Setup and #/wizard/<id>)
  summary       /run/quorate/summary.json as Quorate Heal writes it, with U4's sample of a few days' Heal history

  python3 tests/ui/final_world.py [--out DIR]      writes world-<edition>.json (default: a temporary folder)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "tests"), str(ROOT / "src")]

import dashboard_fixtures  # noqa: E402
from real_machine import machine  # noqa: E402

from quorate.cli import status_json  # noqa: E402
from quorate.engine import Engine  # noqa: E402

EDITIONS = ("consumer-server", "dod-server")
STAMP = re.compile(r"/tmp/[A-Za-z0-9_.-]+/root")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def docker_ps(ctx) -> str:
    """Every compose project Quorate made, one container per service of its stack.json, running and healthy."""
    rows = []
    for name in ctx.stacks.all():
        if not ctx.stacks.is_installed(name):
            continue
        meta = ROOT / "src/stacks" / name / "stack.json"
        services = (json.loads(meta.read_text()).get("services") or [{}]) if meta.is_file() else [{}]
        for svc in services:
            cname = svc.get("container") or f"{name}-{len(rows)}"
            rows.append(json.dumps({"Labels": f"com.docker.compose.project={name},com.docker.compose.service={cname}",
                                    "State": "running", "Status": "Up 3 days (healthy)", "Names": cname}))
    return "\n".join(rows) + "\n"


def lived_in(edition: str) -> dict:
    """The choices of a first setup a person would make (everything else at the module's default)."""
    if edition.startswith("dod"):
        return {"storage": {"apps_disk": "APPS1"}, "files": {"enabled": True}, "cipher": {"enabled": True}}
    return {"storage": {"apps_disk": "APPS1", "media": [{"uuid": "MEDIA1", "name": "movies"}]},
            "share": {"enabled": True, "password": "example-share-password-1"}, "fans": {"enabled": True},
            "files": {"enabled": True}, "apps": {"media": True, "arr": True, "games": True}}


def build(edition: str) -> dict:
    dod = edition.startswith("dod")
    with tempfile.TemporaryDirectory() as tmp:
        ctx = machine(Path(tmp), edition, drivers_ready=True)
        engine = Engine(ctx)
        assert engine.apply({"user": "admin", "modules": lived_in(edition)}), "the dry-run setup failed"
        ctx.runner.on("docker", "ps", stdout=docker_ps(ctx))
        engine = Engine(ctx)
        status = status_json(engine)
        schema = engine.schema()
    status = json.loads(STAMP.sub("", json.dumps(status)))
    schema = json.loads(STAMP.sub("", json.dumps(schema)))

    # the areas' own samples, made by the same real modules with more in them
    ai = json.loads((HERE / "ai/fixtures.json").read_text())["dod-server" if dod else "consumer-server"]
    apps = json.loads((HERE / f"fixtures/apps-{edition}.json").read_text())
    # the apps module's own state on this machine stays (its stacks run here); CIPHER's richer sample (installed,
    # capture accounts, an update) comes from S5's fixture
    apps = {"modules": {"cipher": apps["modules"]["cipher"]}, "state": {"cipher": apps["state"].get("cipher", {})}}
    for src in (ai, apps):
        status["modules"].update(src["modules"])
        status["state"] = {**status.get("state", {}), **src["state"]}
    actions = {f"{m}/{n}": r for m in ("ai", "ai-models") for n, r in ai["actions"].items()}
    shots_apps = _load(HERE / "apps_shots.py", "apps_shots")
    actions.update({f"cipher/{n}": r for n, r in shots_apps.ACTIONS.items()})
    s4 = _load(HERE / "s4/screenshots.py", "s4_shots")
    for n, r in s4.actions(edition).items():
        actions[f"compliance/{n}" if n != "usage" else "files/usage"] = r
    net_shots = _load(HERE / "network_screenshots.py", "net_shots")
    family = json.loads((HERE / "network-samples.json").read_text())["dod" if dod else "consumer"]
    family = json.loads(json.dumps(family))
    # one story on every page: S2's people (identity-fake.js answers list_people with their groups) own S1's
    # sample devices; the compliance score is S4's matrix
    for dev in family.get("devices") or []:
        dev["owner"] = {"mia": "mere"}.get(dev.get("owner"), dev.get("owner"))
    ident = status["modules"].get("identity") or {}
    ident["people"], ident["admins"] = 4, 1
    if dod:
        # fapolicyd in enforce (Jim, 26 Nov): I1 adds `blocked` and the `allow` action; a sample of what it will say
        comp = status["modules"]["compliance"]
        comp.setdefault("fapolicyd", {"mode": "enforce"})
        comp.setdefault("blocked", [{"path": "/home/jdoe/bin/export-tool", "user": "jdoe", "count": 3, "last": "2026-11-26T09:12:00Z"},
                                    {"path": "/opt/vendor/bin/telemetry-agent", "user": "root", "count": 1, "last": "2026-11-25T22:40:00Z"}])
        actions.setdefault("compliance/allow", {"ok": True, "message": "export-tool may run now (added to the trust list with its checksum)."})
    if dod and "compliance/matrix" in actions:
        summ = actions["compliance/matrix"]["values"]["matrix"]["summary"]
        status["modules"]["compliance"]["controls"] = {**status["modules"]["compliance"].get("controls", {}),
                                                        **{k: summ[k] for k in ("total", "met", "partial", "org", "organisation", "not_met")}}
    net = {"status": json.loads(json.dumps(family["status"])), "actions": net_shots.actions(family, False)}
    net["actions"].pop("identity/list_people", None)
    for k in ("network", "firewall"):
        if isinstance(net["status"].get(k), dict):
            net["status"][k]["pending"] = None
            net["status"][k]["pendings"] = []
    summary = dashboard_fixtures.summary(edition)
    # U4's sample of a few days on a real machine: Heal's history, updates waiting, the fan headers (times made absolute)
    dash = dashboard_fixtures.resolve(json.loads((HERE / f"fixtures/dashboard-{edition}.json").read_text()))
    status["heal_log"] = (dash["modules"].get("system") or {}).get("heal_log") or status.get("heal_log") or []
    status["modules"].setdefault("system", {})["heal_log"] = status["heal_log"]
    for key in ("updates", "fans"):
        if key in dash["modules"] and key in status["modules"]:
            status["modules"][key] = {**status["modules"][key], **dash["modules"][key]}
    if not dod:      # a household server on a good day: everything Heal checks is fine (U4's sample had a sick app)
        summary["health"] = "ok"
        for svc in summary.get("services", []):
            svc["ok"], svc["detail"] = True, svc["detail"] if svc["name"] != "Apps" else "29 running"
        summary["public"] = {}
    status["done"] = True
    status.setdefault("hostname", status.get("modules", {}).get("system", {}).get("hostname"))
    return {"edition": edition, "status": status, "schema": schema, "summary": summary, "actions": actions, "net": net}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    out = Path(args.out or tempfile.mkdtemp(prefix="quorate-world-"))
    out.mkdir(parents=True, exist_ok=True)
    for ed in EDITIONS:
        (out / f"world-{ed}.json").write_text(json.dumps(build(ed), indent=1, sort_keys=True))
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
