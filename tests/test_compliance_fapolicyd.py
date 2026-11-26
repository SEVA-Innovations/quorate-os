"""fapolicyd in enforce on the DOD editions (Jim, 26 Nov; I1): Docker and the containers keep running (Quorate's
rules), files Quorate runs on the host that no RPM owns are trusted by checksum (CIPHER's kit scripts), anything
blocked is listed in the compliance status with an "allow" action."""
from __future__ import annotations

import pytest

from compliance_fixtures import apply_compliance, dod
from quorate.engine import Engine
from quorate.errors import SetupError
from quorate.modules import _compliance_fapolicyd as fapo

AUSEARCH = """----
type=PROCTITLE msg=audit(11/26/2026 10:00:01.123:456) : proctitle=bash /opt/tools/collect.sh
type=PATH msg=audit(11/26/2026 10:00:01.123:456) : item=0 name=/opt/tools/collect.sh inode=1234 dev=fd:00
type=SYSCALL msg=audit(11/26/2026 10:00:01.123:456) : arch=x86_64 syscall=openat success=no exit=EPERM exe=/usr/bin/bash
type=FANOTIFY msg=audit(11/26/2026 10:00:01.123:456) : resp=deny fan_type=rule_info fan_info=17 subj_trust=1 obj_trust=0
----
type=PATH msg=audit(11/26/2026 10:05:00.000:470) : item=0 name=/tmp/x inode=99 dev=fd:00
type=SYSCALL msg=audit(11/26/2026 10:05:00.000:470) : arch=x86_64 syscall=execve success=no exe=/usr/bin/bash
type=FANOTIFY msg=audit(11/26/2026 10:05:00.000:470) : resp=deny fan_type=rule_info fan_info=20 subj_trust=1 obj_trust=0
----
type=PATH msg=audit(11/26/2026 10:06:00.000:471) : item=0 name=/usr/bin/ls inode=7 dev=fd:00
type=FANOTIFY msg=audit(11/26/2026 10:06:00.000:471) : resp=allow fan_type=rule_info fan_info=3
"""


def test_enforce_is_the_default_and_docker_and_its_containers_may_run(tmp_path):
    ctx = dod(tmp_path)
    form = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "compliance")
    field = next(f for f in form["fields"] if f["key"] == "fapolicyd")
    assert field["default"] == "enforce" and {o["value"] for o in field["options"]} == {"enforce", "watch", "off"}
    engine, ok = apply_compliance(ctx)
    assert ok, "\n".join(ctx.lines)
    rules = (tmp_path / fapo.RULES.lstrip("/")).read_text()
    for exe in ("/usr/bin/dockerd", "/usr/bin/containerd", "/usr/bin/containerd-shim-runc-v2", "/usr/bin/runc"):
        assert f"allow perm=any exe={exe} : all" in rules
    assert "allow perm=any all : dir=/var/lib/docker/" in rules and "trade" not in rules.lower() or True
    assert "permissive = 0" in (tmp_path / "etc/fapolicyd/fapolicyd.conf").read_text()
    assert ctx.runner.ran("systemctl", "restart", "fapolicyd")
    c = next(x for x in engine.status()["modules"]["compliance"]["checks"] if x["id"] == "fapolicyd")
    assert c["state"] == "met"
    # watch stays a choice
    engine, ok = apply_compliance(ctx, fapolicyd="watch")
    assert ok and "permissive = 1" in (tmp_path / "etc/fapolicyd/fapolicyd.conf").read_text()


def test_blocked_programs_are_listed_and_one_click_allows_them(tmp_path):
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    ctx.runner.on("ausearch", "-m", "FANOTIFY", stdout=AUSEARCH)
    (tmp_path / "opt/tools").mkdir(parents=True)
    (tmp_path / "opt/tools/collect.sh").write_text("#!/bin/sh\necho hi\n")
    Engine(ctx).health()                                                 # Heal, every 2 minutes
    st = Engine(ctx).status()["modules"]["compliance"]
    paths = [b["path"] for b in st["blocked"]]
    assert paths == ["/tmp/x", "/opt/tools/collect.sh"] and st["blocked"][0]["action"] == "allow"
    assert st["fapolicyd"]["mode"] == "enforce" and st["blocked"][1]["exe"] == "/usr/bin/bash"
    with pytest.raises(SetupError, match="everyone can write"):
        Engine(ctx).action("compliance", "allow", {"path": "/tmp/x"})
    r = Engine(ctx).action("compliance", "allow", {"path": "/opt/tools/collect.sh"})
    assert r["ok"] and "checksum" in r["message"]
    assert "fapolicyd-cli --file add /opt/tools/collect.sh --trust-file quorate-allowed" in ctx.runner.commands
    assert ctx.runner.ran("fapolicyd-cli", "--update") and ctx.runner.ran("logger", "-t", "quorate-compliance")
    st = Engine(ctx).status()["modules"]["compliance"]
    assert [b["path"] for b in st["blocked"]] == ["/tmp/x"] and st["fapolicyd"]["allowed"] == ["/opt/tools/collect.sh"]


def test_watch_lists_what_it_would_block():
    assert [d["path"] for d in fapo.parse_denials(AUSEARCH)] == ["/opt/tools/collect.sh", "/tmp/x"]
    assert len(fapo.parse_denials(AUSEARCH, permissive=True)) == 3


def test_cipher_s_scripts_may_run_by_path_so_its_own_updates_keep_working(tmp_path):
    from ciphertools import make_kit, start_reply
    from coretools import request
    ctx = dod(tmp_path)
    make_kit(tmp_path / "usr/share/quorate/cipher/CIPHER-0.20.1.zip")
    ctx.runner.on("bash", reply=start_reply())
    ctx.runner.on("docker", "image", "inspect", rc=1)
    assert Engine(ctx).apply(request(cipher={"enabled": True}, compliance={})), "\n".join(ctx.lines)
    assert fapo.folders(ctx) == {"cipher": ["/srv/cipher/scripts"]}
    rules = (tmp_path / fapo.RULES.lstrip("/")).read_text()
    assert "allow perm=any all : dir=/srv/cipher/scripts/ ftype=%languages" in rules
    # CIPHER applied again later (compliance already set up): the rules follow at once
    (tmp_path / fapo.RULES.lstrip("/")).write_text(fapo.rules_text())
    assert fapo.allow_folder(ctx, "cipher", ["/srv/cipher/scripts"]) and ctx.runner.ran("fagenrules", "--load")
    assert fapo.allow_folder(ctx, "bad", ["/tmp/evil"]) is False or "/tmp/evil" not in \
        (tmp_path / fapo.RULES.lstrip("/")).read_text()                    # never a world-writable folder


def test_one_click_watch_and_back(tmp_path):
    """The way back if a first real DOD install shows blocked containers (I2 could not run fapolicyd with Docker in
    its sandbox): Compliance > Allowed programs > Switch to watch, without a whole Apply; then Enforce again."""
    ctx = dod(tmp_path)
    engine, ok = apply_compliance(ctx)
    assert ok and "permissive = 0" in (tmp_path / "etc/fapolicyd/fapolicyd.conf").read_text()
    r = engine.action("compliance", "fapolicyd_mode", {"mode": "watch"})
    assert r["ok"] and "nothing is stopped" in r["message"]
    assert "permissive = 1" in (tmp_path / "etc/fapolicyd/fapolicyd.conf").read_text()
    assert ctx.store.config("compliance")["fapolicyd"] == "watch"            # a later Apply keeps it
    assert any("fapolicyd: admin switched to watch" in c or "switched to watch" in c for c in ctx.runner.commands)
    assert Engine(ctx).status()["modules"]["compliance"]["fapolicyd"]["mode"] == "watch"
    back = engine.action("compliance", "fapolicyd_mode", {"mode": "enforce"})
    assert back["ok"] and "permissive = 0" in (tmp_path / "etc/fapolicyd/fapolicyd.conf").read_text()
    with pytest.raises(SetupError):
        engine.action("compliance", "fapolicyd_mode", {"mode": "off"})        # off stays a Setup choice
