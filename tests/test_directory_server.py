"""S8: FreeIPA on the Quorate machine — httpd on loopback ports, the gateway's SNI front on 443, the install
without passwords on its command line, the directory's rules, DNS records, removal."""
from __future__ import annotations

import json

import pytest

from dirtools import Engine, box, d, request, secrets_in_argv, state
from quorate.errors import SetupError
from quorate.modules import _directory_conf as conf


def host(ctx, **choices) -> bool:
    return Engine(ctx).apply(request(directory={"enabled": True, "mode": "host-ipa", **choices}),
                             only=["directory"])


def test_hosting_moves_httpd_and_puts_the_sni_front_on_443(tmp_path):
    ctx, kc, mem = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert host(ctx, hbac=True, smartcard=True), "\n".join(ctx.lines)
    http = ctx.path(conf.HTTPD_CONF).read_text()
    ssl = ctx.path(conf.SSL_CONF).read_text()
    assert "Listen 127.0.0.1:8980" in http and "\nListen 80\n" not in http
    assert "Listen 127.0.0.1:8981 https" in ssl and "<VirtualHost _default_:8981>" in ssl and ":443" not in ssl
    assert "ExecStartPre=-" in ctx.path(d.HTTPD_DROPIN).read_text() and "httpd-ports" in ctx.path(d.HTTPD_DROPIN).read_text()
    assert ctx.runner.ran("semanage", "port", "-a", "-t", "http_port_t", "-p", "tcp", "8981")
    stream = ctx.path(d.STREAM_CONF).read_text()
    assert "ssl_preread on;" in stream and "listen 443;" in stream
    assert "quorate.quorate.internal" in stream and "ipa-ca.quorate.internal" in stream
    assert "default" in stream and "127.0.0.1:8982" in stream and "proxy_pass 127.0.0.1:8981;" in stream
    main = ctx.path(d.NGINX_MAIN).read_text().splitlines()
    inc = next(i for i, l in enumerate(main) if l.startswith(conf.STREAM_INCLUDE))
    mods = next(i for i, l in enumerate(main) if "/usr/share/nginx/modules/" in l)
    events = next(i for i, l in enumerate(main) if l.startswith("events"))
    assert mods < inc < events
    gw = ctx.path("/etc/nginx/conf.d/quorate.conf").read_text()
    assert "listen 127.0.0.1:8982 ssl proxy_protocol" in gw and "real_ip_header proxy_protocol;" in gw
    assert "listen 443 ssl" not in gw and "listen [::]:443" not in gw
    assert "server_name quorate.quorate.internal ipa-ca.quorate.internal;" in gw
    assert "proxy_pass http://127.0.0.1:8980;" in gw and "/quorate-ca.crt" in gw
    assert json.loads(ctx.path(d.FRONT).read_text())["passthrough"] == ["quorate.quorate.internal",
                                                                        "ipa-ca.quorate.internal"]
    assert "quorate.quorate.internal" in ctx.path("/etc/hosts").read_text()


def test_the_server_install_takes_its_passwords_on_stdin(tmp_path):
    ctx, kc, mem = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert host(ctx), "\n".join(ctx.lines)
    call = next(c for c in ctx.runner.calls if c.cmd[:4] == (d.python(), "-I", d.RUNNER.as_posix(),
                                                            "ipa-server-install"))
    argv = call.cmd
    assert argv[argv.index("--realm") + 1] == "QUORATE.INTERNAL" and argv[argv.index("--domain") + 1] == \
        "quorate.internal"
    assert argv[argv.index("--hostname") + 1] == "quorate.quorate.internal"
    assert "--no-host-dns" in argv and "--ip-address" in argv and "--setup-dns" not in argv
    admin, dm = ctx.secrets.get(d.ADMIN_SECRET), ctx.secrets.get(d.DM_SECRET)
    assert json.loads(call.input) == {"options": {"--admin-password": admin, "--ds-password": dm}}
    assert secrets_in_argv(ctx, admin, dm, ctx.secrets.get(d.BIND_SECRET)) == []
    # the front was in place before FreeIPA's installer ran (it talks to https://<its name>/ meanwhile)
    order = ctx.runner.commands
    assert order.index(next(c for c in order if c.startswith("nginx -t"))) < \
        order.index(next(c for c in order if "ipa-server-install" in c))
    secret_file = ctx.path(f"/etc/quorate/secrets/{d.ADMIN_SECRET}")
    assert oct(secret_file.stat().st_mode & 0o777) == "0o600"


def test_the_hosted_directory_gets_quorates_rules(tmp_path):
    ctx, kc, mem = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert host(ctx, hbac=True, smartcard=True, admin_sudo=True), "\n".join(ctx.lines)
    pw = mem.state["pwpolicy"]
    assert pw["krbpwdminlength"] == ["15"] and pw["krbpwdmaxfailure"] == ["3"] and pw["krbpwdhistorylength"] == ["5"]
    assert {"quorate-admins", "quorate-users", "cui-users", "auditors"} <= set(mem.state["groups"])
    assert mem.state["sudorules"][d.SUDO_RULE]["groups"] == ["quorate-admins"]
    assert mem.state["hbacrules"][d.HBAC_RULE]["groups"] == ["admins", "quorate-users"]
    assert mem.state["hbacrules"]["allow_all"]["enabled"] is False
    rule = mem.state["certmaprules"][d.CERTMAP_RULE]
    assert rule["ipacertmapmatchrule"] == "<KU>digitalSignature" and "ipacertmapdata" in rule["ipacertmapmaprule"]
    opened = " ".join(c for c in ctx.runner.commands if "firewall" in c)
    for svc in ("kerberos", "kpasswd", "ldap", "ldaps"):
        assert svc in opened, opened
    st = state(ctx)
    assert st["mode"] == "host-ipa" and st["writable"] and st["servers"] == ["quorate.quorate.internal"]
    records = {(r["name"], r["type"]) for r in st["dns_records"]}
    assert ("_kerberos._udp.quorate.internal", "SRV") in records and ("_ldap._tcp.quorate.internal", "SRV") in records
    assert ("_kerberos.quorate.internal", "TXT") in records and ("ipa-ca.quorate.internal", "A") in records
    assert st["dns_served"] is False                       # Network's DNS is off here: the page lists them
    controls = {c["id"]: c["state"] for c in Engine(ctx).module("directory").status(ctx.scoped("directory"))["controls"]}
    assert controls["3.5.7"] == "met" and controls["3.1.8"] == "met" and controls["3.1.1"] == "met"


def test_unbound_serves_the_records_when_dods_dns_is_on(tmp_path):
    ctx, *_ = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    ctx.store.data.setdefault("modules", {})["network"] = {"dns": True}
    ctx.store.state("network").update(enabled=True, ok=True, applied_at="2026-11-26 10:00:00")
    assert host(ctx), "\n".join(ctx.lines)
    text = ctx.path(d.UNBOUND_SNIPPET).read_text()
    assert "local-data: '_kerberos._tcp.quorate.internal. 3600 IN SRV 0 100 88 quorate.quorate.internal.'" in text
    assert "local-data: '_kerberos.quorate.internal. 3600 IN TXT \"QUORATE.INTERNAL\"'" in text
    assert ctx.runner.ran("unbound-checkconf") and state(ctx)["dns_served"] is True


def test_upkeep_puts_httpd_back_on_its_port_after_an_update(tmp_path):
    ctx, *_ = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert host(ctx)
    ctx.path(conf.SSL_CONF).write_text(ctx.path(conf.SSL_CONF).read_text().replace(
        "Listen 127.0.0.1:8981 https", "Listen 443 https"))
    assert Engine(ctx).maintain() == []
    assert "Listen 127.0.0.1:8981 https" in ctx.path(conf.SSL_CONF).read_text()
    assert ctx.runner.ran("systemctl", "try-restart", "httpd")


def test_the_drop_in_script_fixes_the_files_itself(tmp_path, monkeypatch):
    http, ssl = tmp_path / "httpd.conf", tmp_path / "ssl.conf"
    http.write_text("Listen 80\n")
    ssl.write_text("Listen 443 https\n<VirtualHost _default_:443>\n</VirtualHost>\n")
    monkeypatch.setattr(conf, "HTTPD_CONF", str(http))
    monkeypatch.setattr(conf, "SSL_CONF", str(ssl))
    assert conf._main(["x", "httpd-ports"]) == 0
    assert http.read_text() == "Listen 127.0.0.1:8980\n"
    assert "Listen 127.0.0.1:8981 https" in ssl.read_text() and "_default_:8981" in ssl.read_text()
    assert conf.httpd_ports_ok(http.read_text(), ssl.read_text())
    assert conf.httpd_ports(http.read_text(), ssl.read_text()) == (http.read_text(), ssl.read_text())


def test_switching_away_from_hosting_needs_a_clear_yes(tmp_path):
    ctx, *_ = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert host(ctx)
    assert not Engine(ctx).apply(request(directory={"mode": "join-ipa", "domain": "corp.example.test",
                                                    "password": "x-Admin-1234"}), only=["directory"])
    assert any("tick \"Yes, remove the directory" in line for line in ctx.lines)
    assert not ctx.runner.ran("ipa-server-install", "--uninstall")
    assert not Engine(ctx).apply(request(directory={"enabled": False}), only=["directory"])
    assert any("remove it on the Directory page first" in line for line in ctx.lines)


def test_removing_the_hosted_directory_gives_443_back(tmp_path):
    ctx, *_ = box(tmp_path, "dod-server", server="quorate.quorate.internal", realm="QUORATE.INTERNAL")
    assert host(ctx)
    with pytest.raises(SetupError):
        Engine(ctx).action("directory", "remove_server", {"confirm": "nope"})
    assert not ctx.runner.ran("ipa-server-install", "--uninstall")
    r = Engine(ctx).action("directory", "remove_server", {"confirm": "quorate.internal"})
    assert r["ok"] and "port 443 to itself again" in r["message"]
    assert ctx.runner.ran("ipa-server-install", "--uninstall", "--unattended")
    assert not ctx.path(d.FRONT).exists() and not ctx.path(d.STREAM_CONF).exists()
    gw = ctx.path("/etc/nginx/conf.d/quorate.conf").read_text()
    assert "listen 443 ssl" in gw and "proxy_protocol" not in gw and "127.0.0.1:8980" not in gw
    assert ctx.secrets.get(d.ADMIN_SECRET) is None and ctx.secrets.get(d.DM_SECRET) is None
    assert not ctx.path(d.STATE).exists() and ctx.store.state("directory")["enabled"] is False
    assert "quorate.quorate.internal" not in ctx.path("/etc/hosts").read_text()
