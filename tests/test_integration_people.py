"""Integration (I1, wave 3): people (S2), their devices (S1), their files (S4) and their compliance evidence, with
the real modules: devices are counted by username, Quorate's groups exist as Unix groups and follow the people,
and S1's and S2's modules report their NIST SP 800-171 controls in S4's format.
python3 -m pytest tests/test_integration_people.py"""
from __future__ import annotations

import pytest

from coretools import request
from quorate.engine import Engine
from s2tools import act, box


def test_a_device_given_to_a_person_by_name_counts_for_their_username(tmp_path):
    ctx, kc = box(tmp_path)
    r = act(ctx, "identity", "add_person", {"username": "aroha", "name": "Aroha Smith", "email": "aroha@example.org",
                                            "groups": ["family"]})
    assert r.get("ok", True), r
    assert Engine(ctx).apply(request(**{"remote-access": {"enabled": True, "provider": "tailscale"}}),
                             only=["remote-access"])
    out = act(ctx, "remote-access", "enroll_device", {"owner": "Aroha Smith", "name": "Aroha's phone", "kind": "phone"})
    assert out["ok"], out
    devices = act(ctx, "remote-access", "list_devices")["values"]["devices"]
    assert [d["owner"] for d in devices if d["name"] == "Aroha's phone"] == ["aroha"]
    people = act(ctx, "identity", "list_people")["values"]["people"]
    assert next(p for p in people if p["username"] == "aroha")["devices"] == 1


def test_quorates_groups_are_unix_groups_too(tmp_path):
    ctx, kc = box(tmp_path, "dod-server", base="el")
    made = [c for c in ctx.runner.commands if c.startswith("groupadd -r ")]
    assert {"groupadd -r quorate-admins", "groupadd -r cui-users", "groupadd -r auditors"} <= set(made)
    # a person who also has a Unix account follows their groups there (the file services' group folders)
    (tmp_path / "etc/passwd").write_text((tmp_path / "etc/passwd").read_text() + "dana:x:1001:1001::/home/dana:/bin/bash\n")
    (tmp_path / "etc/group").write_text((tmp_path / "etc/group").read_text() + "cui-users:x:990:\nauditors:x:991:\n")
    act(ctx, "identity", "add_person", {"username": "dana", "name": "Dana", "groups": ["cui-users", "auditors"]})
    assert "gpasswd --add dana cui-users" in ctx.runner.commands and "gpasswd --add dana auditors" in ctx.runner.commands


@pytest.mark.parametrize("module", ["firewall", "remote-access", "identity"])
def test_modules_report_their_controls_in_s4s_format(tmp_path, module):
    ctx, kc = box(tmp_path, "dod-server", base="el")
    assert Engine(ctx).apply(request(firewall={"enabled": True}, **{"remote-access": {"enabled": True}}),
                             only=["firewall", "remote-access"])
    controls = Engine(ctx).status()["modules"][module]["controls"]
    assert controls, module
    for c in controls:
        assert set(c) >= {"id", "state", "title", "detail", "evidence"}, c
        assert c["state"] in ("met", "partial", "not_met", "na") and c["id"].count(".") == 2


def test_identity_reports_mfa_for_3_5_3(tmp_path):
    ctx, kc = box(tmp_path, "dod-server", base="el")
    c = {x["id"]: x for x in Engine(ctx).status()["modules"]["identity"]["controls"]}
    assert c["3.5.3"]["state"] in ("met", "partial") and "second step" in c["3.5.3"]["detail"].lower()
    off, kc2 = box(tmp_path / "off", "dod-server", base="el", identity={"mfa": "off"})
    c2 = {x["id"]: x for x in Engine(off).status()["modules"]["identity"]["controls"]}
    assert c2["3.5.3"]["state"] == "not_met"
    # the compliance matrix (S4) takes S1's and S2's claims, with no unknown ids
    from quorate.modules import _compliance_matrix as matrix
    data = matrix.collect_claims(ctx)
    assert "identity" in data["modules"] and "3.5.3" in data["claims"] and not data["unknown"]
