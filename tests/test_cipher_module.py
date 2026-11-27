"""The cipher module in dry runs (a temporary root, a fake runner): installing CIPHER from a kit, its settings, the
gateway route, the setup code (shown once, never logged), updates in the background, capture-station accounts,
GPU / AI per machine, the offline images, health."""
from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from ciphertools import CODE, make_kit, start_reply
from coretools import request, server
from quorate import cli
from quorate.engine import Engine
from quorate.modules import _cipher_kit as kit

DOD = dict(system={"hostname": "cui-box"}, stacks={})


def dod(tmp_path, kit_version="0.20.1", hardware=None, **kw):
    ctx = server(tmp_path, "dod-server", base="el", **({"hardware": hardware} if hardware else {}), **kw)
    if kit_version:
        make_kit(tmp_path / f"usr/share/quorate/cipher/CIPHER-{kit_version}.zip", version=kit_version)
    ctx.runner.on("bash", reply=start_reply())
    ctx.runner.on("docker", "image", "inspect", rc=1)                     # no offline images
    ctx.runner.on("docker", "exec", "cipher-api", "python3", "-m", "api.cli", "first-admin-needed", rc=0)
    return ctx


def env(tmp_path) -> str:
    return (tmp_path / "srv/cipher/.env").read_text()


def every_text(tmp_path) -> str:
    """Everything Quorate wrote that anyone but root-with-CIPHER's-files could see."""
    out = []
    for p in tmp_path.rglob("*"):
        if p.is_file() and "srv/cipher" not in str(p) and p.suffix not in (".zip",):
            try:
                out.append(p.read_text())
            except UnicodeDecodeError:
                pass
    return "\n".join(out)


def test_dod_installs_cipher_by_default_behind_the_gateway(tmp_path):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD)), "\n".join(ctx.lines)
    root = tmp_path / "srv/cipher"
    assert kit.is_installed(root) and (root / "VERSION").read_text().strip() == "0.20.1"
    e = env(tmp_path)
    for key, value in {"CIPHER_HTTP_PORT": "127.0.0.1:8190", "CIPHER_TLS": "0", "CIPHER_ADMIN_SETUP": "browser",
                       "CIPHER_SELF_REPAIR_CRON": "0", "CIPHER_AI_SETUP": "no", "CIPHER_GPU": "cpu",
                       "MEDIAMTX_WEBRTC_ENABLED": "0", "GOPRO_RTMP_BIND": "127.0.0.1"}.items():
        assert kit.env_get(e, key) == value, key
    assert kit.env_get(e, "POSTGRES_PASSWORD") == "cipher"         # CIPHER's own gen-secrets.sh makes it (not us)
    assert stat.S_IMODE((root / ".env").stat().st_mode) == 0o600
    user = (root / kit.USER_COMPOSE).read_text()
    assert kit.is_quorate_file(user) and "com.quorate.heal: cipher" in user and "127.0.0.1:8189:8189/udp" in user
    routes = json.loads((tmp_path / "etc/quorate/routes.json").read_text())
    route = next(r for r in routes["routes"] if r["host"] == "cipher.quorate.internal")
    assert route["upstream"] == "http://127.0.0.1:8190" and route["module"] == "cipher" and route["websocket"]
    assert "server_name cipher.quorate.internal;" in (tmp_path / "etc/nginx/conf.d/quorate.conf").read_text()
    start = ctx.runner.find("bash")
    assert start and start[0].cmd[1].endswith("srv/cipher/scripts/linux-amd64.sh") and start[0].cmd[2] == "start"
    assert "» CIPHER: https://cipher.quorate.internal" in ctx.lines
    assert any("setup code is in Apps > CIPHER" in line for line in ctx.lines)
    assert not any("8189" in c and "add-port" in c for c in ctx.runner.commands)    # WebRTC off on DOD
    saved = json.loads((tmp_path / "etc/quorate/setup.json").read_text())["modules"]["cipher"]
    assert saved["installed"] is True and saved["version"] == "0.20.1" and "setup_code" not in saved


def test_the_setup_code_is_never_logged_and_shown_once_on_request(tmp_path):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD))
    assert CODE in env(tmp_path)                                    # CIPHER's .env (root only) holds it
    assert CODE not in "\n".join(ctx.lines)
    assert "(hidden: shown in the Control Center)" in "\n".join(ctx.lines)
    assert CODE not in every_text(tmp_path)                         # setup.log, setup.json, state, routes ...
    status = Engine(ctx).status()["modules"]["cipher"]
    assert CODE not in json.dumps(status) and status["admin_needed"] is True
    out = Engine(ctx).action("cipher", "show_sign_in", {})
    assert out["secret"] == CODE and out["url"] == "https://cipher.quorate.internal"
    assert CODE not in every_text(tmp_path)
    ctx.runner.on("docker", "exec", "cipher-api", "python3", "-m", "api.cli", "first-admin-needed", rc=3)
    out = Engine(ctx).action("cipher", "show_sign_in", {})
    assert "secret" not in out and "administrator is made" in out["message"]


def test_the_cli_action_answers_one_json_object(tmp_path, capsys):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD))
    import io
    out = io.StringIO()
    assert cli.main(["action", "cipher", "show_sign_in"], ctx=ctx, stdin=io.StringIO("{}"), stdout=out) == 0
    assert json.loads(out.getvalue())["secret"] == CODE


def test_without_a_kit_the_setup_still_finishes_and_says_what_to_do(tmp_path):
    ctx = dod(tmp_path, kit_version=None)
    assert Engine(ctx).apply(request(**DOD)), "\n".join(ctx.lines)
    assert any("no CIPHER kit on this machine yet" in line for line in ctx.lines)
    assert not (tmp_path / "srv/cipher").exists() and not ctx.runner.find("bash")
    health = Engine(ctx).health()["cipher"]
    assert health["ok"] is False and "not installed" in health["detail"]


def test_a_named_kit_that_is_not_one_is_a_plain_error(tmp_path):
    ctx = dod(tmp_path, kit_version=None)
    (tmp_path / "media").mkdir()
    (tmp_path / "media/notes.zip").write_text("x")
    assert not Engine(ctx).apply(request(cipher={"kit_path": "/media/notes.zip"}, **DOD))
    assert any(line.startswith("! CIPHER: notes.zip is not a zip file") for line in ctx.lines)


def test_a_folder_with_other_files_is_never_used(tmp_path):
    ctx = dod(tmp_path)
    (tmp_path / "srv/cipher").mkdir(parents=True)
    (tmp_path / "srv/cipher/thesis.odt").write_text("mine")
    assert not Engine(ctx).apply(request(**DOD))
    assert any("holds other files" in line for line in ctx.lines)
    assert (tmp_path / "srv/cipher/thesis.odt").read_text() == "mine" and not ctx.runner.find("bash")


def test_consumer_editions_offer_cipher_switched_off(tmp_path):
    ctx = server(tmp_path)
    schema = {m["id"]: m for m in Engine(ctx).schema()["modules"]}
    assert schema["cipher"]["default_enabled"] is False and schema["cipher"]["optional"] is True
    live = next(f for f in schema["cipher"]["fields"] if f["key"] == "live_video")
    assert live["default"] is True
    assert not any(f.get("key") == "live_video_warning" for f in schema["cipher"]["fields"])
    assert Engine(ctx).apply(request())
    assert not (tmp_path / "srv/cipher").exists()
    dodschema = {m["id"]: m for m in Engine(dod(tmp_path / "d")).schema()["modules"]}["cipher"]
    assert dodschema["default_enabled"] is True and dodschema["group"] == "Apps"
    assert next(f for f in dodschema["fields"] if f["key"] == "live_video")["default"] is False
    assert any(f.get("key") == "live_video_warning" and "FIPS" in f["label"] for f in dodschema["fields"])


def test_without_its_images_the_first_start_says_it_builds_online_and_what_it_needs(tmp_path):
    """An online install (or the Quorate Master): CIPHER's images are not on the machine, so its first start builds
    them from the internet. The setup page, the status and the apply say so, with the names the server must reach."""
    ctx = dod(tmp_path)
    field = next(f for f in {m["id"]: m for m in Engine(ctx).schema()["modules"]}["cipher"]["fields"]
                 if f.get("key") == "online")
    assert "registry-1.docker.io" in field["label"] and "pypi.org" in field["label"]
    assert "egress allow-list" in field["label"] and "about 20 GB" in field["label"]
    images = Engine(ctx).status()["modules"]["cipher"]["images"]
    assert images["ready"] is False and "huggingface.co" in images["online"]["hosts"]
    assert Engine(ctx).apply(request(**DOD)), "\n".join(ctx.lines)
    text = "\n".join(ctx.lines)
    assert "builds them from the internet" in text and "needs HTTPS to registry-1.docker.io" in text
    probes = [c.cmd[-1] for c in ctx.runner.find("curl") if c.cmd[-1].startswith("https://")]
    assert "https://registry-1.docker.io/" in probes and "https://pypi.org/" in probes
    # afterwards the images are there: no more notice, no more probes
    ctx = dod(tmp_path, kit_version=None)
    assert Engine(ctx).status()["modules"]["cipher"]["images"] == {"ready": True, "online": None}
    assert not any(f.get("key") == "online" for f in
                   {m["id"]: m for m in Engine(ctx).schema()["modules"]}["cipher"]["fields"])
    assert Engine(ctx).apply(request(**DOD))
    assert not [c for c in ctx.runner.find("curl") if c.cmd[-1].startswith("https://")]


def test_without_the_internet_the_first_start_stops_early_and_names_what_it_cannot_reach(tmp_path):
    ctx = dod(tmp_path)
    ctx.runner.on("curl", "-sS", rc=6, stderr="Could not resolve host")
    assert not Engine(ctx).apply(request(**DOD))
    text = "\n".join(ctx.lines)
    assert "cannot reach registry-1.docker.io" in text and "egress allow-list" in text
    assert not [c for c in ctx.runner.find("bash") if "start" in c.cmd]          # CIPHER was not started
    assert kit.is_installed(tmp_path / "srv/cipher")                             # but it is installed, for next time


def test_the_gb10_first_start_names_the_nvidia_sources(tmp_path):
    ctx = dod(tmp_path, hardware={"profile": "nvidia-gb10"})
    images = Engine(ctx).status()["modules"]["cipher"]["images"]
    assert "developer.download.nvidia.com" in images["online"]["hosts"] and images["online"]["disk"] == "30 to 40 GB"


def test_consumer_with_live_video_and_a_gopro(tmp_path):
    ctx = server(tmp_path)
    make_kit(tmp_path / "home/admin/CIPHER-0.20.1.zip")
    ctx.runner.on("bash", reply=start_reply())
    ctx.runner.on("docker", "image", "inspect", rc=1)
    ok = Engine(ctx).apply(request(cipher={"enabled": True, "kit_path": "/home/admin/CIPHER-0.20.1.zip",
                                           "gopro": True, "gopro_cidrs": ["192.168.1.77/32"]}))
    assert ok, "\n".join(ctx.lines)
    e = env(tmp_path)
    assert kit.env_get(e, "MEDIAMTX_WEBRTC_ENABLED") == "1" and kit.env_get(e, "GOPRO_RTMP_BIND") == "0.0.0.0"
    assert kit.env_get(e, "GOPRO_RTMP_ALLOWED_CIDRS") == "192.168.1.77/32"
    assert "!override" not in (tmp_path / "srv/cipher" / kit.USER_COMPOSE).read_text()
    # S1's firewall module (on by default) records the ports under "cipher" and opens them in its LAN zone
    cmds = ctx.runner.commands
    assert "firewall-cmd --zone=quorate-lan --permanent --add-port=8189/udp" in cmds
    assert "firewall-cmd --zone=quorate-lan --permanent --add-port=1935/tcp" in cmds
    lan = (tmp_path / "etc/firewalld/zones/quorate-lan.xml").read_text()
    assert '<port port="8189" protocol="udp"/>' in lan and '<port port="1935" protocol="tcp"/>' in lan
    assert "cipher.quorate.home.arpa" in (tmp_path / "etc/quorate/routes.json").read_text()
    # switched off again: stopped, data kept, ports closed
    ctx2 = server(tmp_path, mounted=True)
    ctx2.runner.on("bash", reply=start_reply())
    assert Engine(ctx2).apply(request(cipher={"enabled": False}))
    down = ctx2.runner.find("bash")
    assert down and down[-1].cmd[2] == "down" and (tmp_path / "srv/cipher/.env").exists()
    assert "firewall-cmd --zone=quorate-lan --permanent --remove-port=8189/udp" in ctx2.runner.commands
    assert "8189" not in (tmp_path / "etc/firewalld/zones/quorate-lan.xml").read_text()
    assert "cipher.quorate.home.arpa" not in (tmp_path / "etc/quorate/routes.json").read_text()


def test_a_second_apply_keeps_the_install_and_never_updates_by_itself(tmp_path):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD))
    (tmp_path / "srv/cipher/local_recordings").mkdir()
    (tmp_path / "srv/cipher/local_recordings/interview.mp4").write_text("x")
    make_kit(tmp_path / "usr/share/quorate/cipher/CIPHER-0.21.0.zip", version="0.21.0")
    ctx2 = dod(tmp_path, kit_version=None, mounted=True)
    assert Engine(ctx2).apply({"user": "admin"}), "\n".join(ctx2.lines)
    assert (tmp_path / "srv/cipher/VERSION").read_text().strip() == "0.20.1"
    assert (tmp_path / "srv/cipher/local_recordings/interview.mp4").exists()
    assert [c.cmd[2] for c in ctx2.runner.find("bash")] == ["start"]
    assert any("CIPHER 0.21.0 is ready to install" in line for line in ctx2.lines)
    status = Engine(ctx2).status()["modules"]["cipher"]
    assert status["update_available"] is True and status["kit_version"] == "0.21.0"
    assert status["kit_path"] == "/usr/share/quorate/cipher/CIPHER-0.21.0.zip"
    assert kit.env_get(env(tmp_path), "CIPHER_SETUP_CODE") == CODE          # CIPHER's own values are kept


def test_a_persons_own_user_compose_is_left_alone(tmp_path):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD))
    own = tmp_path / "srv/cipher" / kit.USER_COMPOSE
    own.write_text("services:\n  cipher-api:\n    environment: {X: 1}\n")
    ctx2 = dod(tmp_path, kit_version=None, mounted=True)
    assert Engine(ctx2).apply({"user": "admin"})
    assert own.read_text().startswith("services:") and any("is your own" in line for line in ctx2.lines)


def test_cipher_not_starting_is_reported(tmp_path):
    ctx = dod(tmp_path)
    ctx.runner.on("bash", reply=start_reply(rc=1))
    assert not Engine(ctx).apply(request(**DOD))
    assert any(line.startswith("! CIPHER: CIPHER did not start (exit 1)") for line in ctx.lines)


# ------------------------------------------------------------------------------------------------ GPU and AI
GB10 = {"profile": "nvidia-gb10", "machine": "NVIDIA GB10", "arch": "aarch64", "memory_gb": 128.0,
        "unified_memory": True, "gpus": [{"pci": "000f:01:00.0", "id": "10de:2e12", "vendor": "nvidia",
                                                           "name": "NVIDIA GB10"}], "nvidia_driver": True, "dri": True}
HALO = {"profile": "amd-halo", "machine": "Ryzen AI Max+ 395", "memory_gb": 128.0, "unified_memory": True,
        "gfx": "gfx1151", "npu": True, "dri": True, "kfd": True, "nvidia_driver": False, "gpus": []}


def test_an_nvidia_machine_whose_docker_has_the_gpu(tmp_path):
    ctx = dod(tmp_path, hardware=GB10)
    ctx.runner.on("docker", "info", "--format", stdout='{"nvidia":{"path":"nvidia-container-runtime"},"runc":{}}\n')
    assert Engine(ctx).apply(request(**DOD, ai={"enabled": False}))      # without Quorate's AI: CIPHER's own vLLM
    e = env(tmp_path)
    assert kit.env_get(e, "CIPHER_GPU") == "nvidia" and kit.env_get(e, "CIPHER_CHAT_ENGINE") == "auto"
    # Quorate's AI (on by default on a GB10) serves the GPU: CIPHER's chat then uses Ollama, not a second vLLM
    ctx2 = dod(tmp_path, kit_version=None, hardware=GB10, mounted=True)
    ctx2.runner.on("docker", "info", "--format", stdout='{"nvidia":{"path":"nvidia-container-runtime"},"runc":{}}\n')
    assert Engine(ctx2).apply(request(ai={"enabled": True}))
    assert kit.env_get(env(tmp_path), "CIPHER_CHAT_ENGINE") == "ollama"


def test_an_nvidia_machine_without_the_container_toolkit_runs_on_the_processor(tmp_path):
    ctx = dod(tmp_path, hardware=GB10)
    ctx.runner.on("docker", "info", "--format", stdout='{"runc":{}}\n')
    assert Engine(ctx).apply(request(**DOD))
    assert kit.env_get(env(tmp_path), "CIPHER_GPU") == "cpu"


class FakeAI:
    def __init__(self, info):
        self.info = info

    def endpoint(self, ctx):
        return self.info


def test_quorates_ai_lemonade_is_used_on_amd(tmp_path):
    ctx = dod(tmp_path, hardware=HALO)
    ctx.secrets.set("ai.lemonade_key", "k3y-from-ai")
    ctx.provide("ai", FakeAI({"engine": "lemonade", "url": "http://127.0.0.1:13305/api/v1",
                              "api_key_secret": "ai.lemonade_key"}))
    eng = Engine(ctx)
    eng.ctx.provide("ai", FakeAI({"engine": "lemonade", "url": "http://127.0.0.1:13305/api/v1",
                                  "api_key_secret": "ai.lemonade_key"}))
    assert eng.apply(request(**DOD))
    e = env(tmp_path)
    assert kit.env_get(e, "CIPHER_GPU") == "cpu"                  # AMD: CIPHER's AI is Lemonade on the host
    assert kit.env_get(e, "LEMONADE_URL") == "http://host.docker.internal:13305"
    assert kit.env_get(e, "LEMONADE_API_KEY") == "k3y-from-ai"
    # Quorate's AI gone: the URL Quorate set is taken back, a hand-set one would be kept
    ctx2 = dod(tmp_path, kit_version=None, hardware=HALO, mounted=True)
    assert Engine(ctx2).apply({"user": "admin"})
    assert kit.env_get(env(tmp_path), "LEMONADE_URL") == ""


def test_on_nvidia_with_quorates_ai_cipher_does_not_start_a_second_vllm(tmp_path):
    ctx = dod(tmp_path, hardware=GB10)
    ctx.runner.on("docker", "info", "--format", stdout='{"nvidia":{}}\n')
    eng = Engine(ctx)
    eng.ctx.provide("ai", FakeAI({"engine": "vllm", "url": "http://127.0.0.1:8000/v1"}))
    assert eng.apply(request(**DOD))
    e = env(tmp_path)
    assert kit.env_get(e, "CIPHER_CHAT_ENGINE") == "ollama" and kit.env_get(e, "LEMONADE_URL") == ""
    assert any("does not offer CIPHER an engine" in line for line in ctx.lines)


def test_a_gpu_change_rebuilds_and_falls_back_when_offline(tmp_path):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD))
    assert json.loads((tmp_path / "var/lib/quorate/cipher.json").read_text())["built_gpu"] == "cpu"
    ctx2 = dod(tmp_path, kit_version=None, hardware=GB10, mounted=True)
    ctx2.runner.on("docker", "info", "--format", stdout='{"nvidia":{}}\n')
    ctx2.runner.on("bash", reply=lambda cmd, _in: (1, "network error", "") if "--build" in cmd else (0, "up", ""))
    assert Engine(ctx2).apply({"user": "admin"}), "\n".join(ctx2.lines)
    assert [c.cmd[2] for c in ctx2.runner.find("bash")] == ["--build", "start"]
    assert kit.env_get(env(tmp_path), "CIPHER_GPU") == "cpu"
    assert any("could not be made for the new setting" in line for line in ctx2.lines)
    ctx3 = dod(tmp_path, kit_version=None, hardware=GB10, mounted=True)
    ctx3.runner.on("docker", "info", "--format", stdout='{"nvidia":{}}\n')
    assert Engine(ctx3).apply({"user": "admin"})
    assert [c.cmd[2] for c in ctx3.runner.find("bash")] == ["start"]      # not tried again by itself
    assert Engine(ctx3).action("cipher", "retry_build", {})["message"]
    ctx4 = dod(tmp_path, kit_version=None, hardware=GB10, mounted=True)
    ctx4.runner.on("docker", "info", "--format", stdout='{"nvidia":{}}\n')
    assert Engine(ctx4).apply({"user": "admin"})
    assert [c.cmd[2] for c in ctx4.runner.find("bash")] == ["--build"]
    assert kit.env_get(env(tmp_path), "CIPHER_GPU") == "nvidia"


# ------------------------------------------------------------------------------------------------ offline
def test_the_offline_images_are_loaded_and_nothing_is_built(tmp_path):
    ctx = dod(tmp_path)
    images = tmp_path / "var/lib/quorate/images"
    images.mkdir(parents=True)
    refs = ctx.stacks.known()["cipher"].images()
    index = {"images": {r: {"file": f"{i}.tar.zst", "sha256": "x", "bytes": 1} for i, r in enumerate(refs)}}
    for i, _ in enumerate(refs):
        (images / f"{i}.tar.zst").write_bytes(b"x")
    (images / "index.json").write_text(json.dumps(index))
    ctx.runner.on("docker", "image", "inspect", rc=0)
    ctx.runner.on("docker", "image", "inspect", "--format", '{{ index .Config.Labels "com.quorate.cipher.variant" }}',
                  stdout="cpu\n")
    assert Engine(ctx).apply(request(**DOD)), "\n".join(ctx.lines)
    load = ctx.runner.find("/usr/libexec/quorate/quorate-images", "load")
    assert load and set(load[0].cmd[2:]) == set(refs)
    assert (tmp_path / "srv/cipher/.cipher-built-version").read_text().strip() == "0.20.1"
    seed = [c for c in ctx.runner.find("docker", "run") if "cipher-models:0.20.1" in c.cmd]
    assert seed and "cipher_cipher-hf-cache:/opt/hf-cache" in seed[0].cmd and "--network" in seed[0].cmd
    state = json.loads((tmp_path / "var/lib/quorate/cipher.json").read_text())
    assert state["built_gpu"] == "cpu" and state["models_seeded"] == "0.20.1"
    assert not any("can take an hour" in line for line in ctx.lines)


def test_offline_images_of_another_version_are_not_used(tmp_path):
    ctx = dod(tmp_path, kit_version="0.21.0")
    ctx.runner.on("docker", "image", "inspect", rc=0)
    assert Engine(ctx).apply(request(**DOD))
    assert not (tmp_path / "srv/cipher/.cipher-built-version").exists()
    assert not ctx.runner.find("/usr/libexec/quorate/quorate-images")


def test_the_image_manifest_names_the_kits_version():
    manifest = Path(__file__).resolve().parents[1] / "src/stacks/cipher"
    data = json.loads((manifest / "stack.json").read_text())
    text = (manifest / "compose.yaml").read_text()
    tags = {line.split(":")[-1].strip() for line in text.splitlines() if "image: cipher-" in line}
    assert tags == {data["kit_version"]} and data["module"] == "cipher" and data["editions"] == ["dod-server", "dod-desktop"]
    assert "profiles: [offline-image-list]" in text


# ------------------------------------------------------------------------------------------------ updates
def installed(tmp_path):
    ctx = dod(tmp_path)
    assert Engine(ctx).apply(request(**DOD))
    make_kit(tmp_path / "media/usb/CIPHER-0.21.0.zip", version="0.21.0")
    return dod(tmp_path, kit_version=None, mounted=True)


def test_an_update_runs_in_the_background_with_ciphers_own_update(tmp_path):
    ctx = installed(tmp_path)
    out = Engine(ctx).action("cipher", "update", {"kit_path": "/media/usb/CIPHER-0.21.0.zip", "when_idle": True})
    assert "0.20.1 to 0.21.0" in out["message"] and "waits until nothing is recorded" in out["message"]
    run = ctx.runner.find("systemd-run")
    assert run and "--unit=quorate-cipher-update" in run[0].cmd and run[0].cmd[-3:] == ("action", "cipher", "update_run")
    req = tmp_path / "var/lib/quorate/cipher-update.json"
    assert stat.S_IMODE(req.stat().st_mode) == 0o600 and json.loads(req.read_text())["to"] == "0.21.0"

    def update(cmd, _in):
        (tmp_path / "srv/cipher/VERSION").write_text("0.21.0\n")
        return 0, f"==> Building the new version\n   Setup code:  {CODE}\nCIPHER is up.\n", ""
    ctx.runner.on("bash", reply=update)
    done = Engine(ctx).action("cipher", "update_run", {})
    assert done["ok"] is True and "0.21.0 is running" in done["message"]
    call = ctx.runner.find("bash")[-1].cmd
    assert call[2:] == ("update", str(tmp_path / "media/usb/CIPHER-0.21.0.zip"), "--yes", "--when-idle")
    log = (tmp_path / "var/log/quorate/cipher-update.log").read_text()
    assert "Building the new version" in log and CODE not in log and "CIPHER 0.21.0 is running" in log
    st = Engine(ctx).action("cipher", "update_status", {"offset": 0})["values"]["update"]
    assert st["state"] == "done" and st["version"] == "0.21.0" and st["running"] is False and st["lines"]
    assert not req.exists()


def test_an_update_needs_a_newer_kit_and_only_one_runs(tmp_path):
    ctx = installed(tmp_path)
    make_kit(tmp_path / "media/usb/CIPHER-0.19.6.zip", version="0.19.6")
    out = Engine(ctx).action("cipher", "update", {"kit_path": "/media/usb/CIPHER-0.19.6.zip"})
    assert out["ok"] is False and "nothing newer" in out["message"] and not ctx.runner.find("systemd-run")
    with pytest.raises(Exception, match="full path"):
        Engine(ctx).action("cipher", "update", {"kit_path": "usb/CIPHER.zip"})
    import fcntl
    lock = tmp_path / "run/quorate/cipher-update.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        out = Engine(ctx).action("cipher", "update", {"kit_path": "/media/usb/CIPHER-0.21.0.zip"})
        assert out["ok"] is False and "already running" in out["message"]
        assert Engine(ctx).status()["modules"]["cipher"]["update"]["running"] is True
        assert Engine(ctx).health()["cipher"]["detail"] == "being updated"


def test_a_failed_update_says_so(tmp_path):
    ctx = installed(tmp_path)
    Engine(ctx).action("cipher", "update", {"kit_path": "/media/usb/CIPHER-0.21.0.zip"})
    ctx.runner.on("bash", reply=lambda cmd, _in: (1, "The update didn't start, so CIPHER 0.20.1 was put back.", ""))
    done = Engine(ctx).action("cipher", "update_run", {})
    assert done["ok"] is False and "0.20.1 is running" in done["message"]
    assert json.loads((tmp_path / "var/lib/quorate/cipher.json").read_text())["update"]["state"] == "failed"


# --------------------------------------------------------------------------------------- capture accounts
def test_add_capture_account_per_the_logins_contract(tmp_path):
    ctx = installed(tmp_path)
    ctx.runner.on("docker", "inspect", stdout="/cipher-api|running|healthy\n")
    seen = {}

    def python(cmd, script):
        seen["script"] = script
        return 0, 'QUORATE-RESULT {"ok": true, "username": "capture-room-2", "role": "operator", "id": "u1", ' \
                  '"password": "Abcd-2345-Efgh-6789"}\n', "log line"
    ctx.runner.on("docker", "exec", "-i", "cipher-api", "python3", "-", reply=python)
    out = Engine(ctx).action("cipher", "add_capture_account", {"name": "Room 2"})
    assert out["secret"] == "Abcd-2345-Efgh-6789" and "capture-room-2" in out["message"] and "operator" in out["message"]
    assert out["values"]["account"]["username"] == "capture-room-2"
    call = ctx.runner.find("docker", "exec", "-i")[0]
    assert "Abcd" not in " ".join(call.cmd) and '\\"username\\": \\"capture-room-2\\"' in seen["script"]
    assert "Abcd-2345" not in every_text(tmp_path)
    accounts = Engine(ctx).action("cipher", "list_capture_accounts", {})["values"]["accounts"]
    assert [a["username"] for a in accounts] == ["capture-room-2"] and "password" not in accounts[0]
    ctx.runner.on("docker", "exec", "-i", "cipher-api", "python3", "-",
                  stdout='QUORATE-RESULT {"ok": true, "username": "capture-room-2", "id": "u1", "code": "switched-off"}\n')
    assert "switched off" in Engine(ctx).action("cipher", "remove_capture_account", {"name": "Room 2"})["message"]
    assert Engine(ctx).action("cipher", "list_capture_accounts", {})["values"]["accounts"] == []


def test_capture_accounts_need_a_running_cipher_and_a_new_name(tmp_path):
    from quorate.errors import SetupError
    ctx = installed(tmp_path)
    ctx.runner.on("docker", "inspect", stdout="/cipher-api|exited|\n")
    with pytest.raises(SetupError, match="not running"):
        Engine(ctx).action("cipher", "add_capture_account", {"name": "Room 2"})
    ctx.runner.on("docker", "inspect", stdout="/cipher-api|running|healthy\n")
    ctx.runner.on("docker", "exec", "-i", "cipher-api", "python3", "-",
                  stdout='QUORATE-RESULT {"ok": false, "code": "exists", "username": "capture-room-2"}\n')
    with pytest.raises(SetupError, match="already has an account"):
        Engine(ctx).action("cipher", "add_capture_account", {"name": "Room 2"})
    with pytest.raises(SetupError, match="not a capture-station account made by Quorate"):
        Engine(ctx).action("cipher", "remove_capture_account", {"name": "admin"})


# ------------------------------------------------------------------------------------------------ health
def test_health_reads_the_containers_and_runs_ciphers_own_self_repair_only_when_on(tmp_path):
    ctx = installed(tmp_path)
    ctx.runner.on("docker", "inspect", stdout="/cipher-db|running|\n/cipher-api|running|healthy\n"
                                              "/cipher-proxy|running|healthy\n")
    h = Engine(ctx).health()["cipher"]
    assert h["ok"] is True and h["public"]["version"] == "0.20.1" and h["services"][0]["restart"] is False
    assert not any(c.cmd[2:3] == ("heal",) for c in ctx.runner.find("bash"))
    (tmp_path / "srv/cipher/ai-state").mkdir()
    (tmp_path / "srv/cipher/ai-state/self-repair.json").write_text('{"enabled": true, "services": true}')
    ctx.runner.on("bash", stdout="[2026-11-26T03:00:00Z] restarted: cipher-worker - unhealthy twice\n")
    ctx.runner.on("docker", "inspect", stdout="/cipher-db|running|\n/cipher-api|running|unhealthy\n")
    ctx.runner.on("curl", rc=22)
    h = Engine(ctx).health()["cipher"]
    assert h["ok"] is False and "cipher-api" in h["detail"] and "cipher-proxy" in h["detail"]
    assert "restarted: cipher-worker" in h["detail"]
    heal = [c for c in ctx.runner.find("bash") if c.cmd[2:3] == ("heal",)]
    assert heal and heal[0].cmd[3] == "--quiet"


def test_ciphers_cron_entry_is_replaced_by_quorate_heal(tmp_path):
    ctx = dod(tmp_path)
    ctx.runner.on("crontab", "-l", stdout=f"*/2 * * * * python3 x # cipher-self-repair {tmp_path}/srv/cipher\n")
    assert Engine(ctx).apply(request(**DOD))
    assert any(c.cmd[-1] == "uninstall" and c.cmd[0] == "python3" for c in ctx.runner.calls)
