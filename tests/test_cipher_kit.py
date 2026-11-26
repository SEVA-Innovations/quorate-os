"""The CIPHER helpers (src/quorate/modules/_cipher_kit.py): the kit, CIPHER's .env, docker-compose.user.yml, the
redaction of CIPHER's output, GPU and AI choices, capture-station accounts. No CIPHER code is needed: a stand-in kit."""
from __future__ import annotations

import json
import stat
import zipfile

import pytest

from ciphertools import CODE, REAL_KIT, make_kit
from quorate.modules import _cipher_kit as kit


# ------------------------------------------------------------------------------------------------------ the kit
def test_a_kit_zip_is_read_and_installed(tmp_path):
    k = kit.Kit.open(make_kit(tmp_path / "CIPHER-0.20.1.zip"))
    assert (k.kind, k.prefix, k.version) == ("zip", "CIPHER/", "0.20.1")
    target = tmp_path / "srv/cipher"
    assert k.install(target) == len(k.files()) >= 8
    assert kit.is_installed(target) and (target / "VERSION").read_text().strip() == "0.20.1"
    assert stat.S_IMODE((target / "scripts/linux-amd64.sh").stat().st_mode) == 0o755
    assert stat.S_IMODE(target.stat().st_mode) == 0o750
    assert not list(tmp_path.glob("srv/.cipher-new-*"))


def test_an_unpacked_kit_folder_works_too(tmp_path):
    k = kit.Kit.open(make_kit(tmp_path / "k.zip"))
    k.install(tmp_path / "unpacked/CIPHER")
    folder = kit.Kit.open(tmp_path / "unpacked")
    assert folder.kind == "dir" and folder.version == "0.20.1"
    assert folder.install(tmp_path / "srv/cipher") == len(k.files())


def test_secrets_and_state_of_a_kit_are_never_copied(tmp_path):
    z = make_kit(tmp_path / "k.zip", extra={".env": "JWT_SECRET=leak\n", "PASSWORDS.txt": "x", "logs/a.log": "x",
                                            "local_recordings/r.mp4": "x", "docker-compose.user.yml": "x",
                                            "api/__pycache__/a.pyc": "x", ".env.local": "x"})
    files = kit.Kit.open(z).files()
    assert ".env.example" in files
    assert not [f for f in files if f.startswith((".env.l", "PASSWORDS", "logs/", "local_recordings/"))
                or f in (".env", "docker-compose.user.yml") or "__pycache__" in f]


def test_installing_over_anything_is_refused(tmp_path):
    k = kit.Kit.open(make_kit(tmp_path / "k.zip"))
    (tmp_path / "srv/cipher").mkdir(parents=True)
    (tmp_path / "srv/cipher/notes.txt").write_text("mine")
    with pytest.raises(kit.KitError, match="not empty"):
        k.install(tmp_path / "srv/cipher")
    assert (tmp_path / "srv/cipher/notes.txt").read_text() == "mine"


@pytest.mark.parametrize("bad,match", [
    ({"../evil": "x"}, "outside its folder"),
    ({"/etc/passwd": "x"}, "outside its folder"),
])
def test_a_zip_with_paths_outside_its_folder_is_refused(tmp_path, bad, match):
    z = make_kit(tmp_path / "k.zip")
    with zipfile.ZipFile(z, "a") as zf:
        for name, text in bad.items():
            zf.writestr(name, text)
    with pytest.raises(kit.KitError, match=match):
        kit.Kit.open(z)


def test_what_is_not_a_kit_says_so(tmp_path):
    (tmp_path / "notes.zip").write_bytes(b"not a zip")
    with pytest.raises(kit.KitError, match="not a zip"):
        kit.Kit.open(tmp_path / "notes.zip")
    with zipfile.ZipFile(tmp_path / "other.zip", "w") as zf:
        zf.writestr("README", "hi")
    with pytest.raises(kit.KitError, match="not a CIPHER kit"):
        kit.Kit.open(tmp_path / "other.zip")
    with pytest.raises(kit.KitError, match="no file or folder"):
        kit.Kit.open(tmp_path / "missing.zip")
    with pytest.raises(kit.KitError, match="no version"):
        kit.Kit.open(make_kit(tmp_path / "v.zip", version="latest"))


def test_versions_compare_like_ciphers_scripts(tmp_path):
    assert kit.newer("0.20.1", "0.20.0") and kit.newer("0.21.0", "0.20.9") and kit.newer("1.0", "0.99.9")
    assert not kit.newer("0.20.1", "0.20.1") and not kit.newer("0.19.6", "0.20.0") and kit.newer("0.1", None)
    for v in ("0.19.6", "0.20.10", "0.20.2"):
        make_kit(tmp_path / f"kits/CIPHER-{v}.zip", version=v)
    assert [p.name for p in kit.packaged_kits(tmp_path / "kits")][0] == "CIPHER-0.20.10.zip"
    assert kit.packaged_kits(tmp_path / "none") == []


@pytest.mark.skipif(not REAL_KIT.is_file(), reason="needs the CIPHER kit")
def test_the_real_kit_is_recognised():
    k = kit.Kit.open(REAL_KIT)
    assert k.version == "0.20.1" and k.prefix == "CIPHER/"
    files = k.files()
    assert "scripts/linux-amd64.sh" in files and "docker-compose.local.gpu-arm64.yml" in files and ".env" not in files


# ------------------------------------------------------------------------------------------------------ .env
def test_env_put_follows_ciphers_kit_env_put():
    text = "# CIPHER_HTTP_PORT=80\nCIPHER_TLS=1\nX=1\nCIPHER_TLS=2\n"
    new = kit.env_put(text, "CIPHER_TLS", "0")
    assert new.count("CIPHER_TLS=") == 1 and kit.env_get(new, "CIPHER_TLS") == "0"
    new = kit.env_put(new, "CIPHER_HTTP_PORT", "127.0.0.1:8190")
    assert new.splitlines()[0] == "CIPHER_HTTP_PORT=127.0.0.1:8190"           # the commented line, in place
    new = kit.env_put(new, "LEMONADE_URL", "http://host.docker.internal:13305")
    assert new.rstrip().endswith("LEMONADE_URL=http://host.docker.internal:13305")
    for bad in ("two words", "it's", "$HOME", "a#b", "x\ny"):
        with pytest.raises(ValueError):
            kit.env_put(new, "K", bad)


def test_env_get_reads_like_ciphers_kit_env_get():
    text = "﻿A=1\nA = '2' \nB=x # note\n#C=3\nD=\"q r\"\n"
    assert kit.env_get(text, "A") == "2" and kit.env_get(text, "B") == "x" and kit.env_get(text, "C") == ""
    assert kit.env_get(text, "D") == "q r"


def test_the_secrets_of_the_env_are_known_to_the_redactor():
    env = f"CIPHER_SETUP_CODE={CODE}\nPOSTGRES_PASSWORD=cipher\nJWT_SECRET={'ab' * 40}\nINITIAL_ADMIN_PASSWORD=\n"
    assert set(kit.known_secrets(env)) == {CODE, "ab" * 40}


# ------------------------------------------------------------------------------------------------- redaction
@pytest.mark.parametrize("line", [
    f"        setup code: {CODE}", f"   Setup code:  {CODE}", f"Password:  {CODE}", f"token={'f' * 48}",
    "        password: Abcd-2345-Efgh-6789", f"the code {CODE} again", "api_key: sk-123456789",
])
def test_no_secret_survives_the_redactor(line):
    out = kit.Redactor([CODE])(line)
    assert CODE not in out and "Abcd-2345" not in out and "f" * 48 not in out and "sk-1234" not in out


@pytest.mark.parametrize("line", [
    "Password:  not shown - it was changed in CIPHER.", "CIPHER is up (AMD64, processor only).",
    "  UI:    http://192.168.1.10:8190/", "==> Building cipher-api", "exit code: 1",
])
def test_ordinary_lines_stay_as_they_are(line):
    assert kit.Redactor([CODE])(line) == line


# ------------------------------------------------------------------------------------- docker-compose.user.yml
def test_user_compose_labels_every_service_and_closes_webrtc_when_off():
    compose = ("services:\n  cipher-db:\n    image: x\n  mediamtx:\n    image: y\n  # note\n  cipher-api:\n"
               "    image: z\nvolumes:\n  data:\n")
    names = kit.compose_services(compose)
    assert names == ["cipher-db", "mediamtx", "cipher-api"]
    off = kit.user_compose(names, live_video=False)
    assert kit.is_quorate_file(off) and off.count("com.quorate.heal: cipher") == 3
    assert "ports: !override" in off and '"127.0.0.1:8189:8189/udp"' in off and "GOPRO_RTMP_BIND" in off
    on = kit.user_compose(names, live_video=True)
    assert "!override" not in on and not kit.is_quorate_file("services: {}\n")
    import yaml   # the compose file parses (the !override tag is compose's own)

    class Loader(yaml.SafeLoader):
        pass
    Loader.add_constructor("!override", lambda loader, node: loader.construct_sequence(node))
    doc = yaml.load(off, Loader=Loader)
    assert doc["services"]["mediamtx"]["ports"][1] == "127.0.0.1:8189:8189/udp"


@pytest.mark.skipif(not REAL_KIT.is_file(), reason="needs the CIPHER kit")
def test_the_real_compose_files_services_are_found():
    with zipfile.ZipFile(REAL_KIT) as zf:
        text = zf.read("CIPHER/docker-compose.yml").decode()
    names = kit.compose_services(text)
    assert {"cipher-setup", "cipher-db", "mediamtx", "cipher-api", "cipher-worker", "cipher-proxy"} <= set(names)
    assert set(kit.CONTAINERS) - {"cipher-mediamtx"} <= set(names)        # container_name of mediamtx is cipher-mediamtx
    assert '"${CIPHER_HTTP_PORT:-80}:80"' in text                         # so 127.0.0.1:8190 binds loopback only


# ------------------------------------------------------------------------------------------------ GPU and AI
@pytest.mark.parametrize("profile,want,ok,mode", [
    ("nvidia-gb10", "auto", True, "nvidia"), ("nvidia", "auto", True, "nvidia"), ("nvidia", "auto", False, "cpu"),
    ("nvidia-gb10", "cpu", True, "cpu"), ("amd-halo", "auto", True, "cpu"), ("cpu", "auto", True, "cpu"),
])
def test_gpu_mode(profile, want, ok, mode):
    assert kit.gpu_mode(profile, want, ok) == mode


def test_nvidia_usable_by_runtime_or_cdi(tmp_path):
    assert kit.nvidia_usable(lambda p: False, '{"nvidia":{"path":"nvidia-container-runtime"},"runc":{}}')
    assert kit.nvidia_usable(lambda p: p == "/etc/cdi/nvidia.yaml", '{"runc":{}}')
    assert not kit.nvidia_usable(lambda p: False, '{"runc":{}}')


@pytest.mark.parametrize("info,url", [
    ({"engine": "lemonade", "url": "http://127.0.0.1:13305/api/v1"}, "http://host.docker.internal:13305"),
    ({"engine": "vllm", "url": "http://127.0.0.1:8000/v1", "lemonade_url": "http://localhost:13305"},
     "http://host.docker.internal:13305"),
    ({"engine": "vllm", "url": "http://127.0.0.1:8000/v1"}, None),
    ({"lemonade_url": "http://10.0.0.5:13305/"}, "http://10.0.0.5:13305"),
    (None, None), ({"lemonade_url": "file:///x"}, None),
])
def test_lemonade_url_for_the_containers(info, url):
    assert kit.lemonade_url(info) == url


# ------------------------------------------------------------------------------------------- capture accounts
@pytest.mark.parametrize("name,user", [("Room 2 camera", "capture-room-2-camera"), ("capture-desk", "capture-desk"),
                                       ("  Ünterview-Raum A ", "capture-nterview-raum-a")])
def test_capture_usernames_follow_ciphers_rule(name, user):
    assert kit.capture_username(name) == user and kit.USERNAME.match(user)


def test_a_capture_name_without_letters_is_refused():
    with pytest.raises(ValueError):
        kit.capture_username(" -- ")


def test_the_capture_script_carries_only_the_name_and_the_least_role():
    script = kit.capture_script("add", "capture-room-2")
    compile(script, "capture", "exec")
    assert '"username": "capture-room-2"' in json.loads(script.split("ARGS = json.loads(", 1)[1].split(")\n", 1)[0])
    assert '"role": "operator"' in json.loads(script.split("ARGS = json.loads(", 1)[1].split(")\n", 1)[0])
    assert "QUORATE-RESULT" in script and "audit.record" in script and "new_passphrase" in script
    assert kit.capture_result("noise\nQUORATE-RESULT {\"ok\": true, \"password\": \"p\"}\n") == {"ok": True, "password": "p"}
    assert kit.capture_result("Traceback ...")["ok"] is False


# -------------------------------------------------------------------------------------------------- update log
def test_the_update_log_is_private_and_read_in_pieces(tmp_path):
    log = tmp_path / "log/cipher-update.log"
    for i in range(5):
        kit.append_log(log, f"line {i}")
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    lines, nxt = kit.read_log(log, 3)
    assert [line.split(" ", 1)[1] for line in lines] == ["line 3", "line 4"] and nxt == 5
    assert kit.read_log(tmp_path / "none", 0) == ([], 0)
