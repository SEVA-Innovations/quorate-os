"""--adopt-cipher: an existing CIPHER moved behind Quorate's gateway (127.0.0.1:8190, route cipher), with a copy of
its settings and automatic rollback; uninstall puts it back on its own ports; Quorate Heal leaves it alone."""
from __future__ import annotations

import json
import os

import pytest

import layertools as lt
from quorate import adapters, heal
from quorate.context import Context
from quorate_layer import cipher, layer
from quorate_layer.host import LayerError

MOVED = "http://127.0.0.1:8190/api/health"
OLD = "http://127.0.0.1/api/health"


def kit_machine(tmp_path, *, tls=False, comes_back=True, gateway_ok=True, env=lt.CIPHER_ENV):
    lt.dgx_root(tmp_path)
    kit = lt.cipher_kit(tmp_path, env=env, tls=tls)
    if os.geteuid() == 0:
        os.chown(kit, 1000, 1000)          # the kit belongs to the DGX OS user, as on the real machine
    m = lt.Machine(tmp_path, cipher=True, tls=tls)

    def start(mach, cmd):
        text = (kit / ".env").read_text()
        if "127.0.0.1:8190" in text:
            mach.ports.pop(80, None)
            mach.ports.pop(443, None) if tls else None
            mach.http.pop(OLD, None)
            mach.http.pop("https://127.0.0.1/api/health", None)
            if comes_back:
                mach.http["https://127.0.0.1:8191/api/health" if tls else MOVED] = 200
                if gateway_ok:
                    mach.http[OLD] = 200           # through the gateway's port 80, once nginx runs
        else:
            mach.ports[80] = "docker-proxy"
            mach.http.pop(MOVED, None)
            mach.http["https://127.0.0.1/api/health" if tls else OLD] = 200
    m.start_hook = start
    return m, kit


def st(tmp_path) -> dict:
    return json.loads((tmp_path / "etc/quorate/layer.json").read_text())


def test_adopt_moves_cipher_behind_the_gateway(tmp_path):
    m, kit = kit_machine(tmp_path)
    original = (kit / ".env").read_bytes()
    host = m.host()
    assert layer.install(host, "consumer-server", yes=True, adopt_cipher=True) == 0
    env = (kit / ".env").read_text()
    assert env.startswith(original.decode()) and env.endswith("CIPHER_HTTP_PORT=127.0.0.1:8190\n")
    assert oct((kit / ".env").stat().st_mode & 0o777) == "0o600"
    backups = list((kit / "backups").glob("quorate-adopt-*.env")) + list((tmp_path / "var/lib/quorate/layer").glob("*"))
    assert len(backups) == 2 and all(b.read_bytes() == original for b in backups)
    assert len(m.starts) == 1
    if os.geteuid() == 0:
        assert m.starts[0][:4] == ["runuser", "-u", "sevadev", "--"]      # as the kit's owner, not root
    assert m.starts[0][-2:] == ["scripts/linux-amd64.sh", "start"]
    record = st(tmp_path)
    assert record["gateway"] == {"http_port": 80, "https_port": 443, "default_upstream": "http://127.0.0.1:8190",
                                 "why": "CIPHER is behind the gateway"}
    assert record["cipher"]["adopted"] and record["cipher"]["original"] == {"CIPHER_HTTP_PORT": None,
                                                                          "CIPHER_HTTPS_PORT": None}
    conf = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    assert "listen 80 default_server;" in conf and "proxy_pass http://127.0.0.1:8190;" in conf
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())["routes"]
    assert [(r["host"], r["upstream"], r["module"]) for r in routes] == [
        ("cipher.quorate.home.arpa", "http://127.0.0.1:8190", "cipher")]
    # Running install again changes nothing about CIPHER.
    assert layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True) == 0
    assert len(m.starts) == 1 and (kit / ".env").read_text() == env


def test_adopt_with_https_cipher(tmp_path):
    m, kit = kit_machine(tmp_path, tls=True)
    assert layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True) == 0
    env = cipher.parse_env((kit / ".env").read_text())
    assert env["CIPHER_HTTP_PORT"] == "127.0.0.1:8190" and env["CIPHER_HTTPS_PORT"] == "127.0.0.1:8191"
    gw = st(tmp_path)["gateway"]
    assert gw["https_port"] == 443 and gw["default_upstream"] == "https://127.0.0.1:8191"


def test_cipher_that_does_not_come_back_is_rolled_back(tmp_path):
    m, kit = kit_machine(tmp_path, comes_back=False)
    original = (kit / ".env").read_bytes()
    with pytest.raises(LayerError, match="put back as it was"):
        layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True)
    assert (kit / ".env").read_bytes() == original                       # byte for byte
    assert len(m.starts) == 2 and m.http.get(OLD) == 200                  # started again, answers as before
    record = st(tmp_path)
    assert record["cipher"]["adopted"] is False and record["cipher"]["history"][-1]["result"] == "rolled back"
    assert record["gateway"]["http_port"] is None and not record["gateway"].get("default_upstream")
    assert record["state"] == "failed"
    assert not (tmp_path / "etc/nginx/conf.d/quorate.conf").exists()


def test_gateway_failure_rolls_cipher_back(tmp_path):
    m, kit = kit_machine(tmp_path, gateway_ok=False)
    original = (kit / ".env").read_bytes()
    with pytest.raises(LayerError, match="gateway could not take CIPHER's place"):
        layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True)
    assert (kit / ".env").read_bytes() == original and len(m.starts) == 2
    record = st(tmp_path)
    assert record["gateway"]["http_port"] is None and record["cipher"]["adopted"] is False
    conf = (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    assert "listen 80" not in conf and "8190" not in conf                # the gateway let port 80 go again


def test_a_cipher_that_is_down_is_not_adopted(tmp_path):
    m, kit = kit_machine(tmp_path)
    m.http.clear()
    original = (kit / ".env").read_bytes()
    with pytest.raises(LayerError, match="does not answer now"):
        layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True)
    assert (kit / ".env").read_bytes() == original and not m.starts


def test_adopt_without_cipher_is_refused_before_anything(tmp_path):
    lt.dgx_root(tmp_path)
    m = lt.Machine(tmp_path)
    with pytest.raises(LayerError, match="no CIPHER kit"):
        layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True)
    assert m.changing() == []


def test_dry_run_adopt_changes_nothing(tmp_path):
    m, kit = kit_machine(tmp_path)
    before = lt.tree_hash(tmp_path)
    host = m.host(dry_run=True)
    assert layer.install(host, "consumer-server", adopt_cipher=True) == 0
    assert lt.tree_hash(tmp_path) == before and not m.starts
    assert any("CIPHER_HTTP_PORT=127.0.0.1:8190" in line for line in host.lines)


def test_uninstall_puts_cipher_back_on_its_own_ports(tmp_path):
    m, kit = kit_machine(tmp_path, env=lt.CIPHER_ENV + "CIPHER_HTTP_PORT=80\n")
    assert layer.install(m.host(), "consumer-server", yes=True, adopt_cipher=True) == 0
    with (kit / ".env").open("a") as fh:
        fh.write("NEW_SETTING_FROM_A_CIPHER_UPDATE=1\n")              # CIPHER changed its .env since: kept
    assert layer.uninstall(m.host(), yes=True) == 0
    env = (kit / ".env").read_text()
    assert cipher.parse_env(env)["CIPHER_HTTP_PORT"] == "80" and "NEW_SETTING_FROM_A_CIPHER_UPDATE=1" in env
    assert cipher.COMMENT not in env
    assert len(m.starts) == 2 and m.http.get(OLD) == 200
    assert not (tmp_path / "etc/nginx/conf.d/quorate.conf").exists()
    assert m.runner.ran("systemctl", "stop", "nginx")
    assert st(tmp_path)["cipher"]["adopted"] is False


def test_set_env_keeps_every_other_line():
    text = "# top\r\nA=1\r\nCIPHER_HTTP_PORT=8080\r\nB='x y'\r\nCIPHER_HTTP_PORT=9\r\n"
    out = cipher.set_env(text, {"CIPHER_HTTP_PORT": "127.0.0.1:8190"})
    assert out == "# top\r\nA=1\r\nCIPHER_HTTP_PORT=127.0.0.1:8190\r\nB='x y'\r\n"
    added = cipher.set_env("A=1", {"CIPHER_HTTP_PORT": "127.0.0.1:8190"})
    assert added == f"A=1\n{cipher.COMMENT}\nCIPHER_HTTP_PORT=127.0.0.1:8190\n"
    assert cipher.set_env(added, {"CIPHER_HTTP_PORT": None}) == f"A=1\n{cipher.COMMENT}\n"


@pytest.mark.parametrize("env,url", [
    ({}, "http://127.0.0.1/api/health"),
    ({"CIPHER_HTTP_PORT": "8080"}, "http://127.0.0.1:8080/api/health"),
    ({"CIPHER_HTTP_PORT": "127.0.0.1:8190"}, "http://127.0.0.1:8190/api/health"),
    ({"CIPHER_HTTP_PORT": "not-a-port"}, "http://127.0.0.1/api/health"),
    ({"CIPHER_TLS": "1"}, "https://127.0.0.1/api/health"),
    ({"CIPHER_TLS": "yes", "CIPHER_HTTPS_PORT": "0.0.0.0:9443"}, "https://127.0.0.1:9443/api/health"),
])
def test_health_url_follows_ciphers_own_rules(env, url):
    assert cipher.health_url(env) == url


def test_detect(tmp_path):
    m, kit = kit_machine(tmp_path)
    info = cipher.detect(m.host())
    assert info["found"] and info["dir"] == lt.CIPHER_DIR and info["version"] == "0.20.1" and info["running"]
    assert info["ports"] == [80] and info["project"] == "cipher" and not info["adopted"]
    with pytest.raises(LayerError, match="No CIPHER kit"):
        cipher.detect(m.host(), "/opt/nothing-here")


def test_heal_leaves_cipher_alone_on_the_layer(tmp_path):
    lt.dgx_root(tmp_path)
    lt.write(tmp_path, "etc/quorate/layer.json", json.dumps({"state": "installed", "cipher": {
        "dir": lt.CIPHER_DIR, "project": "cipher"}}))
    m = lt.Machine(tmp_path)
    rows = lt.cipher_rows()
    rows[1]["Status"] = "Up 3 days (unhealthy)"
    quorate_row = {"Names": "jellyfin", "State": "running", "Status": "Up 1 hour (unhealthy)", "Ports": "",
                   "Labels": "com.docker.compose.project=media,com.docker.compose.project.working_dir="
                             "/srv/stacks/media,com.docker.compose.oneoff=False"}
    m.rows = rows + [quorate_row]
    ctx = Context.dry(tmp_path, base="ubuntu-layer", arch="aarch64", runner=m.runner)
    policy = adapters.heal_policy(ctx)
    assert policy.leave_alone(rows[0]) and policy.leave_alone(rows[1]) and not policy.leave_alone(quorate_row)
    assert not policy.restart_network
    healer = heal.Heal(ctx, now=1000.0)
    healer.state = {"unhealthy": ["cipher-cipher-api-1", "jellyfin"]}
    healer.check_containers()
    restarted = [c for c in m.runner.commands if c.startswith("docker restart")]
    assert restarted == ["docker restart -t 30 jellyfin"]
    assert adapters.heal_policy(Context.dry(tmp_path / "f", base="fedora")).restart_network


def test_install_takes_cipher_over_by_default(tmp_path):
    """Jim, 26 Nov: the layer adopts the existing CIPHER unless told --keep-cipher-port (same backup and rollback)."""
    from quorate_layer import cli
    m, kit = kit_machine(tmp_path)
    assert cli.main(["install", "--edition", "consumer-server", "--yes"], host=m.host()) == 0
    record = st(tmp_path)
    assert record["cipher"]["adopted"] is True and record["gateway"]["http_port"] == 80
    assert "CIPHER_HTTP_PORT=127.0.0.1:8190" in (kit / ".env").read_text()
    assert list((kit / "backups").glob("quorate-adopt-*.env"))
    assert cli.main(["install", "--edition", "consumer-server", "--yes", "--keep-cipher-port", "--adopt-cipher"],
                    host=m.host()) == 1                                  # one or the other


def test_a_failed_default_adoption_rolls_back_and_the_layer_stays_installed(tmp_path):
    m, kit = kit_machine(tmp_path, comes_back=False)
    original = (kit / ".env").read_bytes()
    host = m.host()
    assert layer.install(host, "consumer-server", yes=True) == 0          # a warning, not a failed install
    record = st(tmp_path)
    assert record["state"] == "installed" and record["cipher"]["adopted"] is False
    assert record["cipher"]["history"][-1]["result"] == "rolled back"
    assert (kit / ".env").read_bytes() == original


def test_the_cipher_module_on_the_layer_manages_the_cipher_that_was_there(tmp_path):
    """S6's request: on DGX OS, S5's cipher module takes the CIPHER recorded in layer.json (no second install);
    while the layer keeps it on its own ports, the module says so instead of moving it."""
    import json as _json
    from coretools import server
    from quorate.modules.cipher import Cipher
    ctx = server(tmp_path, "consumer-server", base="ubuntu-layer", arch="aarch64")
    (tmp_path / "etc/quorate").mkdir(parents=True, exist_ok=True)
    (tmp_path / "etc/quorate/layer.json").write_text(_json.dumps({"cipher": {"dir": "/home/jim/cipher",
                                                                             "adopted": False}}))
    view = ctx.scoped("cipher")
    assert Cipher().folder(view, {}) == "/home/jim/cipher"
    from quorate.errors import SetupError
    with pytest.raises(SetupError, match="stays on its own ports"):
        Cipher().apply(view, {})
