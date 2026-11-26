"""Logins for things (S2): TV (Jellyfin viewer), kiosk screens (desktop editions), CIPHER capture stations
(through the cipher module's action, which S5 writes; here a stand-in), and service tokens (Keycloak clients)."""
from __future__ import annotations

import json
import re

import pytest

from s2tools import act, box, kc_client, realm, request, Engine
from quorate.errors import SetupError
from quorate.module import Module
from quorate.modules import _idhelpers as h
from quorate.modules import logins as lg


class FakeJellyfin:
    def __init__(self, key="jf-key"):
        self.key = key
        self.users = {}
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        path = url.split("8096", 1)[1]
        self.calls.append((method, path))
        if f'Token="{self.key}"' not in headers.get("Authorization", ""):
            return 401, {}, b""
        data = json.loads(body) if body else None
        if path == "/Users" and method == "GET":
            return 200, {}, json.dumps([{"Name": u["Name"], "Id": i} for i, u in self.users.items()]).encode()
        if path == "/Users/New":
            uid = f"u{len(self.users) + 1}"
            self.users[uid] = {"Name": data["Name"], "Password": data["Password"],
                               "Policy": {"IsAdministrator": True, "AuthenticationProviderId": "Default"}}
            return 200, {}, json.dumps({"Id": uid, "Name": data["Name"], "Policy": self.users[uid]["Policy"]}).encode()
        m = re.match(r"^/Users/(\w+)(/Policy|/Password)?$", path)
        if m and m.group(2) == "/Policy":
            self.users[m.group(1)]["Policy"] = data
            return 204, {}, b""
        if m and m.group(2) == "/Password":
            if data.get("NewPw"):
                self.users[m.group(1)]["Password"] = data["NewPw"]
            return 204, {}, b""
        if m and method == "DELETE":
            self.users.pop(m.group(1), None)
            return 204, {}, b""
        return 404, {}, b""


def with_logins(tmp_path, edition="consumer-server", **kw):
    ctx, kc = box(tmp_path, edition, **kw)
    assert Engine(ctx).apply(request(logins={"enabled": True, "jellyfin_key": "jf-key"}), only=["logins"])
    ctx.jellyfin_transport = FakeJellyfin()
    return ctx, kc


def test_a_tv_login_can_only_watch(tmp_path):
    ctx, kc = with_logins(tmp_path)
    assert ctx.secrets.get("logins.jellyfin-api-key") == "jf-key"
    assert "jf-key" not in (tmp_path / "etc/quorate/setup.json").read_text()
    r = act(ctx, "logins", "add_login", {"name": "Living room TV", "kind": "tv", "apps": ["jellyfin", "plex"]})
    jf = ctx.jellyfin_transport
    user = next(iter(jf.users.values()))
    assert user["Name"] == "tv-living-room-tv" and user["Password"] == r["secret"] and r["secret"].isalnum()
    policy = user["Policy"]
    assert policy["IsAdministrator"] is False and policy["EnableContentDeletion"] is False
    assert policy["EnableUserPreferenceAccess"] is False and policy["EnableMediaPlayback"] is True
    assert policy["AuthenticationProviderId"] == "Default"            # kept from Jellyfin's own policy
    assert r["qr"] == "http://192.168.1.10:8096" and "Plex Home" in r["message"]
    rows = act(ctx, "logins", "list_logins")["values"]["logins"]
    assert [x["kind"] for x in rows] == ["tv"] and r["secret"] not in json.dumps(rows)
    lid = rows[0]["id"]
    new = act(ctx, "logins", "reset_login", {"id": lid})
    assert user["Password"] == new["secret"] != r["secret"]
    act(ctx, "logins", "remove_login", {"id": lid})
    assert jf.users == {} and act(ctx, "logins", "list_logins")["values"]["logins"] == []


def test_tv_logins_need_the_jellyfin_key_and_are_not_in_dod(tmp_path):
    ctx, kc = box(tmp_path)
    ctx.jellyfin_transport = FakeJellyfin()
    with pytest.raises(SetupError, match="API key"):
        act(ctx, "logins", "add_login", {"name": "TV", "kind": "tv"})
    ctx, kc = box(tmp_path / "d", "dod-server")
    with pytest.raises(SetupError, match="Kind"):
        act(ctx, "logins", "add_login", {"name": "TV", "kind": "tv"})
    assert act(ctx, "logins", "list_logins")["values"]["kinds"] == {"capture": "CIPHER capture station",
                                                                     "service": "Service (API token)"}


def test_a_consumer_kiosk_signs_in_by_itself_into_one_app(tmp_path):
    ctx, kc = box(tmp_path, "consumer-desktop")
    src = tmp_path / "usr/share/quorate/identity"
    src.mkdir(parents=True)
    (src / "quorate-kiosk.desktop").write_text("[Desktop Entry]\nName=Quorate kiosk\n")
    r = act(ctx, "logins", "add_login", {"name": "Hall screen", "kind": "kiosk", "apps": ["homepage"]})
    assert "secret" not in r and "signs in by itself" in r["message"]
    assert ctx.runner.find("useradd")[-1].cmd[-1] == "kiosk-hall-screen"
    assert ctx.runner.find("passwd", "--lock")
    auto = (tmp_path / "etc/sddm.conf.d/20-quorate-kiosk.conf").read_text()
    assert "User=kiosk-hall-screen" in auto and "Session=quorate-kiosk" in auto
    conf = (tmp_path / "home/kiosk-hall-screen/.config/quorate-kiosk.conf").read_text()
    assert "URL=https://homepage.quorate.home.arpa" in conf
    assert (tmp_path / "usr/share/wayland-sessions/quorate-kiosk.desktop").is_file()
    lid = act(ctx, "logins", "list_logins")["values"]["logins"][0]["id"]
    act(ctx, "logins", "remove_login", {"id": lid})
    assert not (tmp_path / "etc/sddm.conf.d/20-quorate-kiosk.conf").exists()
    assert ctx.runner.find("userdel", "--remove")[-1].cmd[-1] == "kiosk-hall-screen"
    assert not (tmp_path / "usr/share/wayland-sessions/quorate-kiosk.desktop").exists()


def test_a_dod_kiosk_never_signs_in_by_itself(tmp_path):
    ctx, kc = box(tmp_path, "dod-desktop")
    r = act(ctx, "logins", "add_login", {"name": "Ops wall", "kind": "kiosk", "url": "https://cipher.quorate.internal",
                                         "autologin": True})
    assert not (tmp_path / "etc/sddm.conf.d/20-quorate-kiosk.conf").exists()
    assert r["secret"] and ctx.runner.find("chpasswd")[-1].input == f"kiosk-ops-wall:{r['secret']}\n"
    assert "not for CUI work" in r["message"]
    with pytest.raises(SetupError, match="web address"):
        act(ctx, "logins", "add_login", {"name": "Bad", "kind": "kiosk", "url": "javascript:alert(1)"})
    ctx, _ = box(tmp_path / "srv", "dod-server")
    with pytest.raises(SetupError, match="Kind"):
        act(ctx, "logins", "add_login", {"name": "Wall", "kind": "kiosk"})


def test_capture_logins_go_through_the_cipher_module_or_say_it_is_missing(tmp_path, monkeypatch):
    ctx, kc = box(tmp_path, "dod-server")
    # DOD editions have S5's cipher module; while CIPHER itself is not installed it says so in plain words
    r = act(ctx, "logins", "add_login", {"name": "Field kit 1", "kind": "capture"})
    assert r["ok"] is False and "CIPHER is not installed yet" in r["message"]
    assert act(ctx, "logins", "list_logins")["values"]["logins"] == []

    calls = []

    class Cipher(Module):
        id = "cipher"
        title = "CIPHER"

        def actions(self):
            return {"add_capture_account": lambda c, p: calls.append(("add", p)) or {      # S5's result shape
                        "message": "Kit can capture.", "secret": "cipher-token-1",
                        "values": {"account": {"username": "capture-field-kit-1", "name": p["name"]}}},
                    "remove_capture_account": lambda c, p: calls.append(("remove", p)) or {"message": "gone"}}

    real_engine = Engine

    def engine_with_cipher(ctx_, modules=None, broken=None):
        e = real_engine(ctx_, modules=modules, broken=broken)
        e.modules = [m for m in e.modules if m.id != "cipher"] + [Cipher()]      # an installed CIPHER
        e.by_id["cipher"] = e.modules[-1]
        return e

    monkeypatch.setattr("quorate.engine.Engine", engine_with_cipher)
    r = act(ctx, "logins", "add_login", {"name": "Field kit 1", "kind": "capture"})
    assert r["secret"] == "cipher-token-1" and calls == [("add", {"name": "Field kit 1"})]
    row = act(ctx, "logins", "list_logins")["values"]["logins"][0]
    assert row["kind"] == "capture" and row["apps"] == ["cipher"]
    act(ctx, "logins", "remove_login", {"id": row["id"]})
    assert calls[-1] == ("remove", {"id": "capture-field-kit-1", "username": "capture-field-kit-1",
                                    "name": "Field kit 1"})


def test_a_service_login_is_a_client_credentials_client(tmp_path):
    ctx, kc = box(tmp_path)
    r = act(ctx, "logins", "add_login", {"name": "Backup job", "kind": "service", "apps": ["files"],
                                         "groups": ["family"]})
    client = kc_client(kc, "svc-backup-job")
    assert client["serviceAccountsEnabled"] and not client["standardFlowEnabled"] and client["secret"] == r["secret"]
    assert client["attributes"]["quorate.kind"] == "service"
    assert r["url"] == "https://auth.quorate.home.arpa/realms/quorate/protocol/openid-connect/token"
    sa = next(u for u in realm(kc)["users"].values() if u.get("serviceAccountClientId") == "svc-backup-job")
    assert any(sa["id"] in g["members"] and g["name"] == "family" for g in realm(kc)["groups"].values())
    # a later apply's clean-up keeps service clients
    assert Engine(ctx).apply(request(identity={}), only=["identity"])
    assert kc_client(kc, "svc-backup-job")
    lid = act(ctx, "logins", "list_logins")["values"]["logins"][0]["id"]
    new = act(ctx, "logins", "reset_login", {"id": lid})
    assert kc_client(kc, "svc-backup-job")["secret"] == new["secret"] != r["secret"]
    act(ctx, "logins", "remove_login", {"id": lid})
    assert kc_client(kc, "svc-backup-job") is None
    with pytest.raises(SetupError, match="administrator"):
        act(ctx, "logins", "add_login", {"name": "Root job", "kind": "service", "groups": ["quorate-admins"]})


def test_names_and_duplicates(tmp_path):
    ctx, kc = box(tmp_path)
    with pytest.raises(SetupError, match="Name"):
        act(ctx, "logins", "add_login", {"name": "!!!", "kind": "service"})
    act(ctx, "logins", "add_login", {"name": "Sync", "kind": "service"})
    with pytest.raises(SetupError, match="already"):
        act(ctx, "logins", "add_login", {"name": "sync", "kind": "service"})
    assert lg.slug("Living Room TV!") == "living-room-tv"
