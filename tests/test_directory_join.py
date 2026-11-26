"""S8: joining FreeIPA / IdM and Active Directory — the commands Quorate builds (never a secret on a command line),
SSSD's snippet next to U3's, authselect features kept, rollback, mode switching, leaving."""
from __future__ import annotations

import json
import runpy

import pytest

from dirtools import Engine, box, d, join, request, secrets_in_argv, state
from quorate.modules import _directory_conf as conf
from quorate.modules import _directory_run as runner

PASSWORD = "Admin-Pass-1234"
U3_SNIPPET = ("[pam]\npam_cert_auth = True\npam_p11_allowed_services = +sddm, +kde, +kde-smartcard, +kscreensaver\n\n"
              "[domain/quorate-local]\nenabled = true\nid_provider = proxy\nproxy_lib_name = files\n")


def runner_calls(ctx, tool: str):
    return [c for c in ctx.runner.calls if c.cmd[:4] == (d.python(), "-I", d.RUNNER.as_posix(), tool)]


def test_join_ipa_with_an_administrator_keeps_the_password_off_every_command_line(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx), "\n".join(ctx.lines)
    calls = runner_calls(ctx, "ipa-client-install")
    assert len(calls) == 1
    argv = calls[0].cmd
    assert argv[argv.index("--domain") + 1] == "corp.example.test"
    assert argv[argv.index("--realm") + 1] == "CORP.EXAMPLE.TEST"
    assert argv[argv.index("--hostname") + 1] == "quorate.corp.example.test"
    assert argv[argv.index("--principal") + 1] == "admin"
    assert "--unattended" in argv and "--mkhomedir" in argv and "--no-ntp" in argv
    assert "--no-sshd" in argv                           # DOD: sshd's settings are the compliance module's
    assert not any(w.startswith("--password") for w in argv)
    assert json.loads(calls[0].input) == {"options": {"--password": PASSWORD}}
    kinit = [c for c in ctx.runner.find("kinit") if "-k" not in c.cmd]
    assert kinit and kinit[0].cmd[-1] == "admin@CORP.EXAMPLE.TEST" and kinit[0].input == f"{PASSWORD}\n"
    bind = ctx.secrets.get(d.BIND_SECRET)
    ldif = ctx.runner.find("ldapmodify")[0]
    assert f"userPassword: {bind}" in ldif.input and "cn=sysaccounts,cn=etc,dc=corp,dc=example,dc=test" in ldif.input
    assert secrets_in_argv(ctx, PASSWORD, bind) == []
    st = state(ctx)
    assert st["mode"] == "join-ipa" and st["writable"] and st["principal"].startswith("quorate/quorate.corp")
    assert mem.state["roles"][d.ROLE]["services"] == [st["principal"]]
    assert set(d.PRIVILEGES) <= set(mem.state["roles"][d.ROLE]["privileges"])
    assert ctx.runner.ran("ipa-getkeytab", "-s", "ipa1.corp.example.test", "-p", st["principal"])
    assert "Admin-Pass" not in ctx.path("/etc/quorate/setup.json").read_text()      # not saved with the choices


def test_join_ipa_with_a_one_time_password(tmp_path):
    ctx, kc, mem = box(tmp_path)
    assert join(ctx, enrol="otp", otp="One-Time-77", password="", federate=False), "\n".join(ctx.lines)
    call = runner_calls(ctx, "ipa-client-install")[0]
    assert "--principal" not in call.cmd and not secrets_in_argv(ctx, "One-Time-77")
    assert json.loads(call.input)["options"]["--password"] == "One-Time-77"
    st = state(ctx)
    assert not st["writable"] and not ctx.runner.ran("ldapmodify")
    assert not [c for c in ctx.runner.find("kinit") if "-k" not in c.cmd]        # no administrator's password


def test_a_missing_password_says_so_before_anything_runs(tmp_path):
    ctx, *_ = box(tmp_path)
    assert not join(ctx, password="")
    assert any("administrator's password" in line for line in ctx.lines)
    assert not runner_calls(ctx, "ipa-client-install")


def test_sssd_snippet_sits_next_to_u3s_and_authselect_keeps_its_features(tmp_path):
    ctx, *_ = box(tmp_path, "dod-desktop")
    ctx.path("/etc/sssd/conf.d").mkdir(parents=True, exist_ok=True)
    ctx.path("/etc/sssd/conf.d/50-quorate-smartcard.conf").write_text(U3_SNIPPET)
    assert join(ctx, smartcard=True), "\n".join(ctx.lines)
    text = ctx.path(d.SSSD_SNIPPET).read_text()
    assert d.SSSD_SNIPPET.startswith("/etc/sssd/conf.d/60-")
    assert "[domain/corp.example.test]" in text and "cache_credentials = True" in text
    assert "[pam]" not in text and "[sssd]" not in text and "quorate-local" not in text
    assert "pam_p11_allowed_services" not in text
    assert ctx.path("/etc/sssd/conf.d/50-quorate-smartcard.conf").read_text() == U3_SNIPPET
    assert oct(ctx.path(d.SSSD_SNIPPET).stat().st_mode & 0o777) in ("0o600", "0o640")
    assert ctx.runner.ran("sssctl", "config-check")
    for feature in ("with-smartcard", "with-faillock", "with-pwhistory"):        # FreeIPA's client dropped them
        assert ctx.runner.ran("authselect", "enable-feature", feature)
    assert not ctx.runner.ran("authselect", "enable-feature", "with-mkhomedir")    # it kept that one


def test_a_failed_join_puts_everything_back(tmp_path):
    ctx, *_ = box(tmp_path)
    ctx.path("/etc/sssd").mkdir(parents=True, exist_ok=True)
    ctx.path("/etc/sssd/sssd.conf").write_text("[sssd]\nservices = nss, pam\n")
    ctx.runner.on(d.python(), "-I", d.RUNNER.as_posix(), "ipa-client-install", rc=1, stdout="Joining realm failed")
    assert not join(ctx)
    assert ctx.runner.ran("ipa-client-install", "--uninstall", "--unattended")
    assert not ctx.path(d.STATE).exists() and not ctx.path(d.SSSD_SNIPPET).exists()
    assert ctx.path("/etc/sssd/sssd.conf").read_text() == "[sssd]\nservices = nss, pam\n"
    assert any("could not join corp.example.test" in line for line in ctx.lines)
    assert ctx.store.state("directory").get("ok") is False


def test_a_second_apply_does_not_join_again(tmp_path):
    ctx, *_ = box(tmp_path)
    assert join(ctx)
    assert Engine(ctx).apply(request(directory={"enabled": True}), only=["directory"]), "\n".join(ctx.lines)
    assert len(runner_calls(ctx, "ipa-client-install")) == 1


def test_active_directory_on_consumer_editions(tmp_path):
    ctx, *_ = box(tmp_path, "consumer-server")
    assert join(ctx, mode="join-ad", domain="ad.example.test", principal="Administrator", computer_ou="OU=Servers",
                smartcard=True, federate=False), "\n".join(ctx.lines)
    call = ctx.runner.find("realm", "join")[0]
    assert call.cmd[-1] == "ad.example.test" and "--user" in call.cmd and "--computer-ou=OU=Servers" in call.cmd
    assert "--membership-software=adcli" in call.cmd and "--client-software=sssd" in call.cmd
    assert call.input == f"{PASSWORD}\n" and not secrets_in_argv(ctx, PASSWORD)
    text = ctx.path(d.SSSD_SNIPPET).read_text()
    assert "ad_gpo_map_interactive = +kde, +kde-smartcard, +kscreensaver" in text
    assert "[certmap/ad.example.test/quorate-smartcard]" in text and "altSecurityIdentities" in text
    assert state(ctx)["mode"] == "join-ad" and not state(ctx)["writable"]


def test_active_directory_is_refused_in_fips_mode_with_the_reason(tmp_path):
    ctx, *_ = box(tmp_path, "dod-server")
    assert not join(ctx, mode="join-ad", domain="ad.example.test")
    assert any("FIPS 140-3 mode allows only the SHA-2 kinds" in line for line in ctx.lines)
    assert not ctx.runner.ran("realm", "join")
    schema = Engine(ctx).schema_of(Engine(ctx).module("directory"))
    ad = next(o for o in schema["fields"][0]["options"] if o["value"] == "join-ad")
    assert ad["disabled"] is True and "FIPS" in ad["help"]


def test_switching_from_ipa_to_ad_leaves_ipa_first(tmp_path):
    ctx, *_ = box(tmp_path, "consumer-server")
    assert join(ctx, federate=False)
    assert join(ctx, mode="join-ad", domain="ad.example.test", federate=False), "\n".join(ctx.lines)
    cmds = ctx.runner.commands
    leave = next(i for i, c in enumerate(cmds) if c.startswith("ipa-client-install --uninstall"))
    joined = next(i for i, c in enumerate(cmds) if c.startswith("realm join"))
    assert leave < joined
    assert state(ctx)["mode"] == "join-ad" and not ctx.path(d.KEYTAB).exists()


def test_switching_off_leaves_the_domain_and_undoes_the_files(tmp_path):
    ctx, *_ = box(tmp_path)
    assert join(ctx)
    assert Engine(ctx).apply(request(directory={"enabled": False}), only=["directory"]), "\n".join(ctx.lines)
    assert ctx.runner.ran("ipa-client-install", "--uninstall", "--unattended")
    assert not ctx.path(d.SSSD_SNIPPET).exists() and not ctx.path(d.STATE).exists()
    assert ctx.secrets.get(d.BIND_SECRET) is None
    assert ctx.provider("directory") is None                          # providers leave with their module


def test_discover_tells_ipa_from_ad(tmp_path):
    ctx, *_ = box(tmp_path)
    r = Engine(ctx).action("directory", "discover", {"domain": "corp.example.test"})
    found = r["values"]["discovered"]
    assert found["kind"] == "ipa" and found["realm"] == "CORP.EXAMPLE.TEST" and found["servers"] == ["10.9.8.5"]
    assert "ipa-client" in found["packages"] and r["values"]["mode"] == "join-ipa"
    r = Engine(ctx).action("directory", "discover", {"domain": "ad.example.test"})
    assert r["values"]["discovered"]["kind"] == "ad" and r["values"]["discovered"]["allowed"] is False
    assert "FIPS" in r["message"]
    ctx.runner.on("realm", "discover", rc=1, stdout="")
    r = Engine(ctx).action("directory", "discover", {"domain": "nothing.example"})
    assert r["ok"] is False and "No FreeIPA or Active Directory domain" in r["message"]


def test_the_runner_adds_passwords_only_inside_its_own_process(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        runner.build_argv("ipa-client-install", ["--unattended"], {"--domain": "x"})       # not a password option
    with pytest.raises(ValueError):
        runner.build_argv("ipa-client-install", ["--password=oops"], {})
    with pytest.raises(ValueError):
        runner.build_argv("rm", [], {})
    argv = runner.build_argv("ipa-server-install", ["-U"], {"--admin-password": "a1", "--ds-password": "d1"})
    assert argv == ["/usr/sbin/ipa-server-install", "-U", "--admin-password=a1", "--ds-password=d1"]
    tool = tmp_path / "fake-ipa-client-install"
    out = tmp_path / "seen.json"
    tool.write_text(f"import sys, json\njson.dump(sys.argv, open({str(out)!r}, 'w'))\nsys.exit(3)\n")
    monkeypatch.setitem(runner.TOOLS, "ipa-client-install", (str(tool), {"--password"}))
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"options": {"--password": "s3cret"}})))
    assert runner.main(["_directory_run.py", "ipa-client-install", "--unattended"]) == 3
    assert json.loads(out.read_text()) == [str(tool), "--unattended", "--password=s3cret"]


def test_renderers_for_sssd_and_authselect():
    assert conf.authselect_restore(["with-smartcard", "with-faillock", "with-mkhomedir"],
                                   ["with-mkhomedir", "with-sudo"]) == ["with-smartcard", "with-faillock"]
    assert conf.parse_authselect("sssd with-sudo with-smartcard\n") == ("sssd", ["with-sudo", "with-smartcard"])
    text = conf.sssd_snippet("ipa", "Corp.Example.Test", smartcard=True)
    assert "[domain/corp.example.test]" in text and "certmap" not in text      # IdM sends its certmap rules itself
    assert conf.suffix_of("CORP.EXAMPLE.TEST") == "dc=corp,dc=example,dc=test"
    runpy.run_path(conf.__file__, run_name="not_main")                           # the file also runs as a script
