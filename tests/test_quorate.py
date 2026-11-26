"""Quorate 1's tests of the setup, heal and fan decisions, on the Quorate 2 layout (no root, no Docker needed):
python3 -m pytest tests/"""
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from quorate import fans, heal, stacks  # noqa: E402
from quorate.context import Context  # noqa: E402
from quorate.errors import SetupError  # noqa: E402
from quorate.modules import storage  # noqa: E402
from quorate.util import safe_name  # noqa: E402

STACK_FILES = sorted((ROOT / "src/stacks").glob("*/compose.yaml"))


def host_port(mapping: str) -> str:
    """The host side of a compose port mapping: "8080:80", "${QUORATE_BIND:-0.0.0.0}:3000:3000", "2456-2457:..."."""
    text = re.sub(r"\$\{QUORATE_BIND[^}]*\}", "BIND", str(mapping))
    text = re.sub(r"\$\{[A-Z_]+:-([^}]*)\}", r"\1", text)           # ${CRAFTY_PORTS:-25500-25600}: its default
    parts = text.split("/")[0].split(":")
    return parts[-2] if len(parts) >= 2 else parts[0]


@pytest.fixture
def ctx(tmp_path):
    return Context.dry(tmp_path)


# --------------------------------------------------------------------------------------------------- stacks
@pytest.mark.parametrize("path", STACK_FILES, ids=lambda p: p.parent.name)
@pytest.mark.parametrize("gpu,dri", [(False, False), (True, True)])
def test_stacks_parse_with_and_without_gpu(path, gpu, dri):
    doc = yaml.safe_load(stacks.switch_markers(path.read_text(), gpu=gpu, dri=dri))
    assert doc["services"]
    for name, svc in doc["services"].items():
        assert svc.get("restart") in ("unless-stopped", "always"), f"{name} must come back by itself"
        assert svc.get("container_name") == name


def test_every_stack_has_a_template_and_metadata():
    found = stacks.discover(ROOT / "src/stacks")
    assert {p.parent.name for p in STACK_FILES} == set(found)
    assert {p.parent.name for p in (ROOT / "src/stacks").glob("*/stack.json")} == set(found)


def test_gpu_markers_switch_on():
    text = (ROOT / "src/stacks/media/compose.yaml").read_text()
    on = yaml.safe_load(stacks.switch_markers(text, gpu=True, dri=True))["services"]
    off = yaml.safe_load(stacks.switch_markers(text, gpu=False, dri=False))["services"]
    for app in ("plex", "jellyfin", "tdarr"):
        assert on[app]["devices"] == ["/dev/dri:/dev/dri"]
        assert on[app]["deploy"]["resources"]["reservations"]["devices"][0]["driver"] == "nvidia"
        assert "devices" not in off[app] and "deploy" not in off[app]


def test_stack_env_vars_are_all_provided(ctx):
    """Every ${VAR} a stack uses without a default is made by Quorate Setup."""
    for stack in ctx.stacks.known().values():
        env = ctx.stacks.env_for(stack, {}, {}, {"HOMEPAGE_ALLOWED_HOSTS": "x:3000"} if stack.id == "core" else {})
        for var in re.findall(r"\$\{([A-Z_]+)\}", stack.compose.read_text()):
            assert var in env, f"{stack.id}: {var} has no value"


def test_ports_published_are_in_the_firewall_service():
    xml = (ROOT / "src/files/usr/lib/firewalld/services/quorate.xml").read_text()
    allowed = {(proto, port) for proto, port in re.findall(r'protocol="(\w+)" port="([\d-]+)"', xml)}
    for path in STACK_FILES:
        for svc in yaml.safe_load(stacks.switch_markers(path.read_text(), gpu=True, dri=True))["services"].values():
            for mapping in svc.get("ports", []):
                if str(mapping).startswith("127.0.0.1:"):
                    continue                     # loopback only (blueprint 3.5): nothing to open on the LAN
                proto = "udp" if str(mapping).endswith("/udp") else "tcp"
                assert (proto, host_port(mapping)) in allowed, f"{path.parent.name}: {mapping} not opened"


def test_homepage_links_every_chosen_app():
    known = stacks.discover(ROOT / "src/stacks")
    cfg = stacks.homepage_config([known["core"], known["media"], known["network"]], "192.168.68.10")
    services = yaml.safe_load(cfg["services.yaml"])
    names = {list(item)[0] for group in services for items in group.values() for item in items}
    assert {"Plex", "Jellyfin", "Seerr", "Tdarr", "AdGuard Home", "Dockge", "Cockpit"} <= names
    assert "Homepage" not in names
    plex = [item["Plex"] for group in services for items in group.values() for item in items if "Plex" in item][0]
    assert plex["href"] == "http://192.168.68.10:32400/web" and plex["container"] == "plex"


def test_allowed_hosts():
    assert stacks.allowed_hosts("10.0.0.5", "quorate", ["100.64.0.1", "quorate.tail.ts.net"]) == \
        "10.0.0.5:3000,quorate:3000,quorate.local:3000,localhost:3000,127.0.0.1:3000,100.64.0.1:3000," \
        "quorate.tail.ts.net:3000"


# --------------------------------------------------------------------------------------------------- secrets
def test_secrets_made_once_and_kept(ctx):
    monitoring = ctx.stacks.get("monitoring")
    first = ctx.stacks.env_for(monitoring, {})
    again = ctx.stacks.env_for(monitoring, first)
    fresh = ctx.stacks.env_for(monitoring, {})          # the .env lost: the secret store still has it
    assert len(first["DUPLICATI_KEY"]) == 48 and again["DUPLICATI_KEY"] == first["DUPLICATI_KEY"]
    assert fresh["DUPLICATI_KEY"] == first["DUPLICATI_KEY"]


def test_no_secret_in_saved_config(tmp_path):
    """setup.json must not keep passwords or the Plex claim."""
    ctx = Context.dry(tmp_path)
    ctx.runner.on("pdbedit", rc=1)
    from quorate.engine import Engine
    request = {"user": "admin", "modules": {
        "share": {"enabled": True, "password": "share-secret-1"},
        "stacks": {"media": True, "media.plex_claim": "claim-AbCdEf123456", "game-servers": True,
                   "game-servers.valheim_password": "valheim-secret", "game-servers.palworld_password": "pal-secret"}}}
    assert Engine(ctx).apply(request)
    saved = (tmp_path / "etc/quorate/setup.json").read_text()
    for secret in ("share-secret-1", "claim-AbCdEf123456", "valheim-secret", "pal-secret"):
        assert secret not in saved
    assert "plex_claim" not in saved and "password" not in saved
    assert (tmp_path / "etc/quorate/setup.json").stat().st_mode & 0o077 == 0


def test_plex_claim_is_checked(ctx):
    media = ctx.stacks.get("media")
    with pytest.raises(SetupError, match="claim"):
        ctx.stacks.env_for(media, {}, {"plex_claim": "not-a-claim"})
    assert ctx.stacks.env_for(media, {}, {"plex_claim": "claim-AbCdEf123456"})["PLEX_CLAIM"] == "claim-AbCdEf123456"


def test_env_rejects_values_that_break_dotenv(ctx):
    for bad in ("it's mine", "two\nlines"):
        with pytest.raises(SetupError):
            ctx.stacks.env_for(ctx.stacks.get("game-servers"), {}, {"valheim_password": bad})
    spaced = ctx.stacks.env_for(ctx.stacks.get("game-servers"), {}, {"valheim_password": "has space $HOME #1"})
    text = stacks.env_text(spaced)
    assert "VALHEIM_PASSWORD='has space $HOME #1'" in text          # quoted: compose takes it literally


def test_env_files_read_back_what_was_written(tmp_path):
    env = {"A": "plain", "B": "with space", "C": "a$b#c"}
    (tmp_path / ".env").write_text(stacks.env_text(env))
    assert stacks.read_env(tmp_path / ".env") == env


def test_no_credentials_in_the_image_sources():
    pattern = re.compile(r"""(tskey-|claim-[A-Za-z0-9]{10,}|BEGIN (RSA|OPENSSH|EC) PRIVATE|password\s*[:=]\s*["'][^"'{$\s])""",
                         re.I)
    for path in list((ROOT / "src").rglob("*")) + [ROOT / "kickstart/quorate.ks"]:
        if path.is_file() and path.suffix not in (".pyc",) and "__pycache__" not in path.parts:
            text = path.read_text(errors="replace")
            hits = [m.group(0) for m in pattern.finditer(text) if "claim-xxxx" not in m.group(0)]
            assert not hits, f"{path}: {hits}"


# --------------------------------------------------------------------------------------------------- fstab
DISK_NTFS = {"uuid": "0123ABCD", "fstype": "ntfs", "name": "movies"}
DISK_XFS = {"uuid": "1111-2222", "fstype": "xfs"}


def test_fstab_block():
    block = storage.fstab_block(DISK_XFS, [DISK_NTFS], 1000, 13000, 24)
    lines = block.strip().splitlines()
    assert lines[0] == storage.FSTAB_BEGIN and lines[-1] == storage.FSTAB_END
    assert "UUID=1111-2222  /srv  xfs  defaults,noatime,nofail,x-systemd.device-timeout=15s  0 2" in block
    assert "UUID=0123ABCD  /mnt/media/movies  ntfs3  uid=1000,gid=13000,umask=002,noatime,windows_names,nofail" in block
    assert "tmpfs  /mnt/ramcache  tmpfs  size=24G" in block
    assert all("nofail" in line for line in lines if line.startswith("UUID="))


def test_fstab_block_dod_is_hardened_and_has_no_ramcache():
    block = storage.fstab_block(DISK_XFS, [], 1000, 13000, None, hardened=True)
    assert "defaults,noatime,nodev,nosuid,nofail" in block and "ramcache" not in block


def test_fstab_block_replaced_not_duplicated():
    original = "UUID=abc / xfs defaults 0 0\n"
    once = storage.replace_block(original, storage.fstab_block(None, [DISK_NTFS], 1000, 13000, 8))
    twice = storage.replace_block(once, storage.fstab_block(None, [], 1000, 13000, 8))
    assert twice.count(storage.FSTAB_BEGIN) == 1
    assert twice.startswith(original)
    assert "movies" not in twice


def test_ramcache_size():
    gib = 1024 ** 3
    assert storage.ramcache_size(64 * gib) == 24
    assert storage.ramcache_size(16 * gib) == 6
    assert storage.ramcache_size(1 * gib) == 1


def test_pick_disks_skips_the_system_disk():
    tree = [
        {"name": "nvme0n1", "path": "/dev/nvme0n1", "type": "disk", "model": "SYS", "children": [
            {"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "type": "part", "fstype": "vfat", "uuid": "EFI1",
             "mountpoints": ["/boot/efi"], "size": 600 << 20},
            {"name": "nvme0n1p2", "path": "/dev/nvme0n1p2", "type": "part", "fstype": "xfs", "uuid": "BOOT",
             "mountpoints": ["/boot"], "size": 1 << 30},
        ]},
        {"name": "sda", "path": "/dev/sda", "type": "disk", "model": "WD 14TB", "tran": "sata", "children": [
            {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "ntfs", "uuid": "MEDIA1", "label": "Movies",
             "mountpoints": [None], "size": 14 * 10 ** 12},
        ]},
        {"name": "sdb", "path": "/dev/sdb", "type": "disk", "fstype": "xfs", "uuid": "APPS", "mountpoints": [],
         "size": 2 * 10 ** 12},
    ]
    found = {d["uuid"]: d for d in storage.pick_disks(tree)}
    assert set(found) == {"MEDIA1", "APPS"}
    assert found["MEDIA1"]["label"] == "Movies" and found["MEDIA1"]["fstype"] == "ntfs"


def test_appdata_folders_are_found():
    text = (ROOT / "src/stacks/games/compose.yaml").read_text()
    folders = [str(f) for f in stacks.host_folders(text)]
    assert "/srv/appdata/crafty/config" in folders and all(f.startswith("/srv/appdata/") for f in folders)
    assert "/srv/appdata/romm/mysql" in folders          # inline ["...:..."] lists too
    assert not any(":" in f for f in folders)


def test_names_are_safe():
    assert safe_name("My Movies!") == "my-movies"
    assert safe_name("../../etc") == "etc"
    assert safe_name("my_server", underscore=False) == "my-server"


# --------------------------------------------------------------------------------------------------- heal
def row(name, status, state="running", project="media"):
    return {"Names": name, "Status": status, "State": state,
            "Labels": f"com.docker.compose.project={project},com.docker.compose.oneoff=False"}


def test_heal_restarts_only_after_two_unhealthy_runs():
    state = {}
    assert heal.decide_containers([row("plex", "Up 3 hours (unhealthy)")], state, 1000) == []
    assert heal.decide_containers([row("plex", "Up 3 hours (unhealthy)")], state, 1120) == \
        [("plex", "unhealthy for 4 minutes")]


def test_heal_forgets_a_recovered_container():
    state = {}
    heal.decide_containers([row("plex", "Up (unhealthy)")], state, 0)
    heal.decide_containers([row("plex", "Up (healthy)")], state, 120)
    assert heal.decide_containers([row("plex", "Up (unhealthy)")], state, 240) == []


def test_heal_rate_limit_and_give_up():
    state, actions = {}, []
    for i in range(12):
        actions += heal.decide_containers([row("sonarr", "Up (unhealthy)")], state, i * 120)
    restarts = [a for a in actions if a[1] != "GAVE UP"]
    assert len(restarts) == heal.CONTAINER_LIMIT
    assert ("sonarr", "GAVE UP") in actions
    assert sum(1 for a in actions if a[1] == "GAVE UP") == 1


def test_heal_starts_crashed_but_not_stopped_containers():
    state = {}
    crashed = heal.decide_containers([row("radarr", "Exited (1) 2 minutes ago", "exited")], state, 0)
    stopped = heal.decide_containers([row("bazarr", "Exited (0) 2 minutes ago", "exited"),
                                      row("tdarr", "Exited (143) 1 minute ago", "exited")], state, 0)
    assert crashed == [("radarr", "exited with error 1")] and stopped == []


def test_heal_ignores_containers_outside_the_stacks():
    rows = [{"Names": "mine", "Status": "Up (unhealthy)", "State": "running", "Labels": ""}]
    state = {}
    heal.decide_containers(rows, state, 0)
    assert heal.decide_containers(rows, state, 120) == []


def test_heal_reads_only_the_quorate_fstab_block():
    text = "UUID=a / xfs defaults 0 0\n" + storage.fstab_block(DISK_XFS, [DISK_NTFS], 1000, 13000, 8) + \
        "UUID=z /mnt/other ext4 defaults 0 0\n"
    assert heal.quorate_mounts(text) == ["/srv", "/mnt/media/movies"]


# --------------------------------------------------------------------------------------------------- fans
CURVE = fans.DEFAULT_CURVE


def test_fan_curve():
    assert fans.duty_for(35, None, CURVE, None) == CURVE["floor_pct"]
    assert fans.duty_for(75, None, CURVE, None) == 100
    mid = fans.duty_for(60, None, CURVE, None)
    assert CURVE["floor_pct"] < mid < 100


def test_fan_full_speed_without_a_temperature():
    assert fans.duty_for(None, None, CURVE, 40) == 100


def test_fan_hot_disks_pull_the_fans_up():
    assert fans.duty_for(40, 50, CURVE, None) == 100
    assert fans.duty_for(40, 46, CURVE, None) > CURVE["floor_pct"]


def test_fan_hysteresis():
    hot = fans.duty_for(65, None, CURVE, None)
    slightly_cooler = fans.duty_for(63, None, CURVE, hot)
    assert slightly_cooler == hot                      # a 2 °C dip does not change the fan speed
    much_cooler = fans.duty_for(50, None, CURVE, hot)
    assert much_cooler < hot


def test_fans_find_writable_headers_and_skip_gpus(tmp_path):
    for n, name in ((0, "nct6798"), (1, "amdgpu")):
        chip = tmp_path / f"sys/class/hwmon/hwmon{n}"
        chip.mkdir(parents=True)
        (chip / "name").write_text(name + "\n")
        (chip / "pwm1").write_text("128\n")
        (chip / "pwm1_enable").write_text("5\n")
        (chip / "fan1_input").write_text("900\n")
    found = fans.Fans(tmp_path).channels()
    assert [c["name"] for c in found] == ["nct6798"]
    assert found[0]["rpm"] == 900 and found[0]["duty_pct"] == 50


# --------------------------------------------------------------------------------------------------- branding
def test_os_release_is_a_remix_without_fedora_name_as_product():
    text = (ROOT / "src/release/os-release").read_text()
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert values["NAME"] == '"Quorate OS"' and values["ID"] == "quorate" and values["ID_LIKE"] == "fedora"
    assert "a Fedora Remix" in values["PRETTY_NAME"]
    assert values["PLATFORM_ID"] == '"platform:f45"'


def test_kickstart_keeps_fedora_branding_out():
    ks = (ROOT / "kickstart/quorate.ks").read_text()
    pkgs = ks[ks.index("%packages"):ks.index("%end")]
    for line in ("-fedora-release*", "-fedora-logos", "quorate-release", "quorate-logos", "-generic-logos", "docker-ce",
                 "-podman"):
        assert line in pkgs.splitlines()
    # no root password and no user: the web installer must ask for the administrator account
    assert not re.search(r"^(user|rootpw)\b", ks, re.M)


def test_the_stack_json_files_are_json():
    for meta in (ROOT / "src/stacks").glob("*/stack.json"):
        json.loads(meta.read_text())
