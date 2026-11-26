"""R1-010 fixed: on DOD nobody is in the docker group (root without sudo or an audit trail): the system module adds
the administrator to media only and takes anyone out of docker; the compliance audit rules record every use of
Docker's socket and programs; the accounts check says not met while someone is in it. Consumer editions keep the
administrator in docker. python3 -m pytest tests/review/test_r1_docker_group.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from compliance_fixtures import apply_compliance, dod  # noqa: E402
from coretools import request, server  # noqa: E402

from quorate.engine import Engine  # noqa: E402
from quorate.modules import _compliance_config as cfg  # noqa: E402


def with_docker_member(tmp_path):
    import re
    group = tmp_path / "etc/group"
    text = re.sub(r"(?m)^docker:.*$\n?", "", group.read_text())
    group.write_text(text + "docker:x:975:admin\n")


def test_dod_takes_the_administrator_out_of_docker(tmp_path):
    ctx = server(tmp_path, "dod-server")
    with_docker_member(tmp_path)
    assert Engine(ctx).apply(request(system={}), only=["system"])
    c = ctx.runner.commands
    assert "usermod -aG media admin" in c and not any("docker" in x for x in c if x.startswith("usermod"))
    assert "gpasswd --delete admin docker" in c


def test_consumer_keeps_the_docker_group(tmp_path):
    ctx = server(tmp_path, "consumer-server")
    assert Engine(ctx).apply(request(system={}), only=["system"])
    assert "usermod -aG media,docker admin" in ctx.runner.commands


def test_docker_is_audited_and_a_member_is_not_met(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    rules = (tmp_path / "etc/audit/rules.d" / cfg.AUDIT_FILES["quorate"]).read_text()
    assert "-w /var/run/docker.sock -p rwxa -k docker" in rules and "-w /usr/bin/docker -p x -k docker" in rules
    with_docker_member(tmp_path)
    check = next(x for x in engine.status()["modules"]["compliance"]["checks"] if x["id"] == "accounts")
    assert check["state"] == "not_met" and "docker group" in check["detail"]
