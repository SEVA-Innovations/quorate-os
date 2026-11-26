"""R1-013 fixed: on DOD the tools that work around the DOD controls start off (Dockge, Portainer and Watchtower hold
the Docker socket; Filebrowser changes files outside the audited shares; Duplicati reads every app's data as root):
compose profiles, no routes or Homepage links for them, a toggle per part in Setup > Apps, and the compliance report
names whichever an administrator turns on (3.4.6/3.4.7). Consumer editions keep them on.
python3 -m pytest tests/review/test_r1_dod_tools.py"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compliance_fixtures import dod  # noqa: E402
from coretools import request, server  # noqa: E402

from quorate import stacks as stacklib  # noqa: E402
from quorate.engine import Engine  # noqa: E402

DOCKER_TOOLS = {"dockge", "portainer"}
FILE_TOOLS = {"filebrowser", "duplicati"}


def routes(tmp_path):
    p = tmp_path / "etc/quorate/routes.json"
    return json.dumps(json.loads(p.read_text())) if p.exists() else ""


def test_dod_starts_without_them(tmp_path):
    ctx = server(tmp_path, "dod-server")
    assert Engine(ctx).apply(request(stacks={"monitoring": True}), only=["stacks"]), "\n".join(ctx.lines)
    assert stacklib.read_env(tmp_path / "srv/stacks/core/.env")["COMPOSE_PROFILES"] == ""
    assert stacklib.read_env(tmp_path / "srv/stacks/monitoring/.env")["COMPOSE_PROFILES"] == ""
    names = {s.get("container") for st in ctx.stacks.all().values() for s in st.services}
    assert not names & (DOCKER_TOOLS | FILE_TOOLS), names
    assert not any(f'"{r}' in routes(tmp_path) for r in ("dockge", "portainer", "filebrowser", "duplicati"))
    form = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "stacks")
    toggles = {f["key"]: f["default"] for f in form["fields"] if ".profile." in f["key"]}
    assert toggles == {"core.profile.docker-tools": False, "monitoring.profile.file-tools": False}


def test_consumer_keeps_them(tmp_path):
    ctx = server(tmp_path, "consumer-server")
    assert Engine(ctx).apply(request(stacks={"monitoring": True}), only=["stacks"])
    assert stacklib.read_env(tmp_path / "srv/stacks/core/.env")["COMPOSE_PROFILES"] == "docker-tools"
    assert stacklib.read_env(tmp_path / "srv/stacks/monitoring/.env")["COMPOSE_PROFILES"] == "file-tools"
    names = {s.get("container") for st in ctx.stacks.all().values() for s in st.services}
    assert DOCKER_TOOLS | FILE_TOOLS <= names


def test_an_administrator_turns_them_on_and_the_report_says_so(tmp_path):
    ctx = dod(tmp_path)
    engine = Engine(ctx)
    assert engine.apply(request(stacks={"monitoring": True, "core.profile.docker-tools": True}, compliance={}))
    assert stacklib.read_env(tmp_path / "srv/stacks/core/.env")["COMPOSE_PROFILES"] == "docker-tools"
    check = next(c for c in Engine(ctx).status()["modules"]["compliance"]["checks"] if c["id"] == "least_functionality")
    assert check["state"] == "partial" and "Docker socket" in check["detail"] and "Dockge" in check["detail"]
