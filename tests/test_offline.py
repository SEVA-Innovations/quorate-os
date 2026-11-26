"""Tests for the offline installer's pieces (no root, no Docker needed): python3 -m pytest tests/

build/offline-ks.py (the kickstart that installs from the image), build/offline-images.py (which app images go on
it, per edition and architecture), src/libexec/quorate-images (loading them on the server) and Quorate Setup's use
of it. The kickstarts are the ones build/editions.py makes for each edition."""
import importlib.machinery
import importlib.util
import difflib
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


offline_ks = load(ROOT / "build/offline-ks.py", "offline_ks")
offline_images = load(ROOT / "build/offline-images.py", "offline_images")
sys.path.insert(0, str(ROOT / "src"))  # quorate-images and Setup's image helpers now live in the quorate package (A1)
from quorate import images, stacks as setup  # noqa: E402
editions = load(ROOT / "build/editions.py", "quorate_editions_offline")


def kickstart(edition="consumer-server", arch="x86_64", offline=False):
    return editions.render_kickstart(editions.merge(edition, arch, offline, allow_missing=True))


KS = kickstart()
EDITIONS = ["consumer-server", "consumer-desktop", "dod-server", "dod-desktop"]


# ---------------------------------------------------------------------------------------------- the kickstart
def sources(text: str) -> str:
    return text.split("# BEGIN sources\n", 1)[1].split("# END sources\n", 1)[0]


def test_the_offline_kickstart_installs_only_from_the_image():
    ks = offline_ks.offline(KS)
    block = sources(ks)
    assert "url --url=file:///run/install/repo/quorate-repo" in block
    commands = [l for l in block.splitlines() if l and not l.startswith("#")]
    assert commands == ["url --url=file:///run/install/repo/quorate-repo"]
    assert not re.search(r"^(url|repo) .*https?://", ks, re.M)  # no network source anywhere
    # everything outside the sources block is the same kickstart
    assert ks.replace(block, "") == KS.replace(sources(KS), "")


def test_the_online_kickstart_keeps_its_network_sources():
    block = sources(KS)
    assert "mirrors.fedoraproject.org" in block and "download.docker.com/linux/fedora" in block
    assert "file:///run/install/repo/quorate-repo" in block
    el = sources(kickstart("dod-server"))
    assert "repo.almalinux.org" in el and "download.docker.com/linux/rhel" in el and "/epel/10/" in el
    assert "file:///run/install/repo/quorate-repo" in el


@pytest.mark.parametrize("edition", EDITIONS)
@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
def test_every_editions_offline_kickstart_installs_only_from_the_image(edition, arch):
    online, offline = kickstart(edition, arch), kickstart(edition, arch, offline=True)
    assert offline == offline_ks.offline(offline)                  # the build's own offline kickstart
    # Same kickstart apart from the offline marks, plus whole %post blocks that only offline images have (the AI
    # pack copy of the ai fragment); they can sit before later blocks (gb10 on aarch64), so compare as a diff.
    a, b = offline_ks.offline(online).splitlines(), offline.splitlines()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if op == "replace":
            assert i2 - i1 == j2 - j1 and all("offline" in x or "QUORATE_OFFLINE=1" in x for x in b[j1:j2]), b[j1:j2]
        elif op == "insert":
            block = [x for x in b[j1:j2] if x]
            assert block[0].startswith("%post") and block[-1] == "%end" and "QUORATE_OFFLINE=1" in "\n".join(block)
        else:
            assert op == "equal", (op, a[i1:i2])
    commands = [l for l in sources(offline).splitlines() if l and not l.startswith("#")]
    assert commands == ["url --url=file:///run/install/repo/quorate-repo"]
    assert not re.search(r"^(url|repo) .*https?://", offline, re.M)


def test_a_kickstart_without_the_sources_block_is_refused():
    with pytest.raises(SystemExit):
        offline_ks.offline("url --url=https://example.org\n")


def test_the_installer_copies_the_app_images_to_the_new_system():
    post = KS.split("%post --nochroot", 1)[1].split("%end", 1)[0]
    assert "/run/install/repo/quorate-images" in post
    assert "${ANA_INSTALL_PATH:-/mnt/sysroot}/var/lib/quorate/images" in post
    assert 'if [ -f "$src/index.json" ]' in post  # nothing to do on the online image
    assert "quorate-images" in re.search(r"^services --enabled=(\S+)", KS, re.M).group(1)


# ------------------------------------------------------------------------------------------ which images go on
def test_every_stack_image_goes_on_the_image_except_the_game_servers():
    refs = offline_images.images(ROOT / "src/stacks")
    stacks = {p.parent.name: p.read_text() for p in (ROOT / "src/stacks").glob("*/compose.yaml")}
    for name, text in stacks.items():
        found = re.findall(r"^\s*image:\s*(\S+)", text, re.M)
        if name in offline_images.SKIP_STACKS:
            assert not set(found) & set(refs)
        else:
            assert set(found) <= set(refs), name
    assert "lscr.io/linuxserver/plex:1.43.5" in refs and "mariadb:11.8" in refs        # pinned (S5)
    assert len(refs) == len(set(refs))


def test_the_offline_images_follow_the_editions_stacks(tmp_path):
    for edition in EDITIONS:
        plan = editions.merge(edition, "x86_64", True, allow_missing=True)
        refs = [r for r, _, _ in editions.offline_images(plan)]
        assert "louislam/dockge:1" in refs                         # the core stack, every edition
        has_media = "lscr.io/linuxserver/plex:1.43.5" in refs
        assert has_media is edition.startswith("consumer")          # no Plex, *arr or games on DOD
        assert not set(refs) & set(offline_images.compose_images(ROOT / "src/stacks/game-servers/compose.yaml"))


def test_stack_json_narrows_the_images(tmp_path):
    stacks = tmp_path / "stacks"
    for name, image in (("a", "x/a:1"), ("b", "x/b:1"), ("c", "x/c:1"), ("d", "x/d:1")):
        (stacks / name).mkdir(parents=True)
        (stacks / name / "compose.yaml").write_text(f"services:\n  {name}:\n    image: {image}\n")
    (stacks / "b/stack.json").write_text(json.dumps({"id": "b", "editions": ["consumer-server"]}))
    (stacks / "c/stack.json").write_text(json.dumps({"id": "c", "arch": ["x86_64"]}))
    (stacks / "d/stack.json").write_text(json.dumps({"id": "d", "offline": False}))
    pick = lambda ed, arch: [r for r, _, _ in offline_images.plan(stacks, ["a", "b", "c", "d"], ed, arch)]  # noqa
    assert pick("consumer-server", "x86_64") == ["x/a:1", "x/b:1", "x/c:1"]
    assert pick("dod-server", "aarch64") == ["x/a:1"]
    with pytest.raises(SystemExit):
        offline_images.plan(stacks, ["missing"], "dod-server", "x86_64")
    assert offline_images.plan(stacks, ["missing", "a"], "dod-server", "x86_64", allow_missing=True)[0][0] == "x/a:1"
    out = subprocess.run([sys.executable, str(ROOT / "build/offline-images.py"), str(stacks), "--stacks", "a,c",
                          "--edition", "dod-server", "--arch", "aarch64"], capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout == "x/a:1\tx/a:1\tx_a_1.tar.zst\n"


@pytest.mark.parametrize("ref,mirrored", [
    ("mariadb:11", "mirror.gcr.io/library/mariadb:11"),
    ("louislam/dockge:1", "mirror.gcr.io/louislam/dockge:1"),
    ("lscr.io/linuxserver/plex:latest", "lscr.io/linuxserver/plex:latest"),
    ("ghcr.io/gethomepage/homepage:latest", "ghcr.io/gethomepage/homepage:latest"),
    ("registry.gitlab.com/crafty-controller/crafty-4:latest", "registry.gitlab.com/crafty-controller/crafty-4:latest"),
])
def test_only_docker_hub_images_come_from_the_mirror(ref, mirrored):
    assert offline_images.fetch_from(ref, "mirror.gcr.io") == mirrored
    assert offline_images.fetch_from(ref, "") == ref


def test_archive_names_are_safe_and_distinct():
    refs = offline_images.images(ROOT / "src/stacks")
    names = [offline_images.archive_name(r) for r in refs]
    assert len(set(names)) == len(names)
    assert all(re.fullmatch(r"[A-Za-z0-9._-]+\.tar\.zst", n) for n in names)


# ------------------------------------------------------------------------------- loading them on the server
@pytest.fixture
def server(tmp_path, monkeypatch):
    """A fake Docker: `image inspect REF` succeeds for loaded images; `load -i FILE` loads the ref written in FILE
    (a file holding "FAIL" fails)."""
    state = tmp_path / "loaded.txt"
    state.write_text("")
    docker = tmp_path / "docker"
    docker.write_text(f"""#!/bin/bash
state={state}
if [ "$1 $2" = "image inspect" ]; then grep -qxF "$3" "$state"; exit $?; fi
if [ "$1" = load ]; then
  ref=$(cat "$4"); [ "$ref" = FAIL ] && exit 1
  echo "$ref" >> "$state"; echo "Loaded image: $ref"; exit 0
fi
exit 2
""")
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    directory = tmp_path / "images"
    directory.mkdir()
    monkeypatch.setattr(images, "DOCKER", str(docker))
    monkeypatch.setattr(images, "IMAGES_DIR", directory)
    monkeypatch.setattr(images, "LOCK", tmp_path / "lock")

    def add(ref, content=None):
        name = offline_images.archive_name(ref)
        (directory / name).write_text(content or ref)
        doc = images.read_index(directory)
        digest = hashlib.sha256((content or ref).encode()).hexdigest()
        doc["images"][ref] = {"file": name, "sha256": digest, "bytes": 10}
        images.write_index(doc, directory)
        return directory / name

    def loaded():
        return [l for l in state.read_text().splitlines() if l]

    return type("Server", (), {"dir": directory, "add": staticmethod(add), "loaded": staticmethod(loaded),
                               "state": state})


def test_every_waiting_image_is_loaded_and_its_archive_freed(server):
    a = server.add("lscr.io/linuxserver/plex:latest")
    b = server.add("mariadb:11")
    assert images.load(None, server.dir) == 0
    assert sorted(server.loaded()) == ["lscr.io/linuxserver/plex:latest", "mariadb:11"]
    assert not a.exists() and not b.exists()
    st = images.status(server.dir)
    assert st["waiting"] == [] and st["loaded"] == ["lscr.io/linuxserver/plex:latest", "mariadb:11"]


def test_only_the_asked_images_are_loaded(server):
    server.add("lscr.io/linuxserver/plex:latest")
    keep = server.add("mariadb:11")
    images.load(["lscr.io/linuxserver/plex:latest", "not/on-the:image"], server.dir)
    assert server.loaded() == ["lscr.io/linuxserver/plex:latest"]
    assert keep.exists() and images.status(server.dir)["waiting"] == ["mariadb:11"]


def test_an_image_docker_already_has_is_not_loaded_again(server):
    path = server.add("mariadb:11")
    server.state.write_text("mariadb:11\n")
    assert images.load(None, server.dir) == 0
    assert server.loaded() == ["mariadb:11"] and not path.exists()


def test_a_failed_load_keeps_the_archive_for_the_next_try(server):
    path = server.add("mariadb:11", content="FAIL")
    assert images.load(None, server.dir) == 1
    assert path.exists() and images.status(server.dir)["waiting"] == ["mariadb:11"]


def test_a_damaged_archive_is_dropped_and_left_to_dockers_pull(server, tmp_path):
    good = server.add("lscr.io/linuxserver/sonarr:latest")
    bad = server.add("mariadb:11")
    bad.write_text("mariadb:11 but cut short on a bad USB stick")
    assert images.load(None, server.dir) == 1
    assert server.loaded() == ["lscr.io/linuxserver/sonarr:latest"]
    assert not good.exists() and not bad.exists()
    doc = images.read_index(server.dir)
    assert doc["images"]["mariadb:11"].get("damaged") is True
    assert images.status(server.dir)["waiting"] == []
    setup_dir = server.dir
    assert setup.images_on_disk(["mariadb:11"], setup_dir) == []   # so Setup lets Docker pull it


def test_no_index_means_nothing_to_load(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "LOCK", tmp_path / "lock")
    assert images.load(None, tmp_path / "missing") == 0
    assert images.status(tmp_path / "missing") == {"waiting": [], "waiting_bytes": 0, "loaded": []}


def test_the_command_line(server, monkeypatch, capsys):
    server.add("mariadb:11")
    assert images.main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["waiting"] == ["mariadb:11"]
    assert images.main(["load", "--all"]) == 0
    assert server.loaded() == ["mariadb:11"]


# ------------------------------------------------------------------------------------- Quorate Setup uses it
def test_setup_finds_a_stacks_images(tmp_path):
    compose = tmp_path / "compose.yaml"
    compose.write_text("services:\n  a:\n    image: mariadb:11\n  b:\n    image: 'rommapp/romm:latest'  # ROM\n"
                       "  c:\n    image: mariadb:11\n")
    assert setup.stack_images(compose) == ["mariadb:11", "rommapp/romm:latest"]
    assert setup.stack_images(tmp_path / "missing.yaml") == []


def test_setup_loads_only_what_the_install_image_brought(tmp_path):
    (tmp_path / "x.tar.zst").write_text("x")
    (tmp_path / "index.json").write_text(json.dumps({"images": {
        "mariadb:11": {"file": "x.tar.zst"},
        "rommapp/romm:latest": {"file": "gone.tar.zst"},  # already loaded: its archive was freed
    }}))
    assert setup.images_on_disk(["mariadb:11", "rommapp/romm:latest", "other:1"], tmp_path) == ["mariadb:11"]
    assert setup.images_on_disk(["mariadb:11"], tmp_path / "none") == []


def test_the_loader_is_packaged_and_starts_by_itself():
    spec = (ROOT / "rpms/quorate-os.spec").read_text()
    assert "cp -a src/files/. %{buildroot}/" in spec          # every file of src/files, the units among them
    assert "quorate-images.service" in re.search(r"^%systemd_post .*$", spec, re.M).group(0)
    preset = (ROOT / "src/release/80-quorate.preset").read_text()
    assert "enable quorate-images.service" in preset
    unit = (ROOT / "src/files/usr/lib/systemd/system/quorate-images.service").read_text()
    assert "ConditionPathExists=/var/lib/quorate/images/index.json" in unit
    assert "ExecStart=/usr/libexec/quorate/quorate-images load --all" in unit
    assert os.access(ROOT / "src/libexec/quorate-images", os.X_OK)


def test_build_sh_help_names_the_offline_build():
    out = subprocess.run([str(ROOT / "build.sh"), "--help"], capture_output=True, text=True)
    assert out.returncode == 0
    assert "--offline" in out.stdout and "set -euo" not in out.stdout


def test_the_container_efi_workaround_also_covers_mkksiso():
    """mkksiso makes a FAT EFI image too: the mtools workaround must run even when lorax's boot.iso is reused."""
    text = (ROOT / "build" / "inside.sh").read_text()
    fix = text.index('python3 "$ROOT/build/lorax-mtools.py"')
    assert fix < text.index('if [ -n "${QUORATE_REUSE_LORAX:-}" ]') < text.index("mkksiso --ks")


def test_the_offline_build_reuses_fetched_images_per_arch():
    text = (ROOT / "build" / "inside.sh").read_text()
    assert 'OFF="$OUT/offline-$EDITION-$ARCH"' in text and 'CACHE="$OUT/image-cache-$ARCH"' in text
    assert "QUORATE_REFRESH_IMAGES" in text and '--override-arch "$DARCH"' in text
    assert 'rm -rf "$IMG"' in text            # an edition's image folder holds only its own images
    assert '"$OUT/offline/quorate-images/$file"' in text   # Quorate 1's x86_64 archives are reused


def test_build_sh_takes_offline():
    out = subprocess.run(["bash", str(ROOT / "build.sh"), "--nope"], capture_output=True, text=True)
    assert out.returncode == 2 and "Unknown option" in out.stdout
    text = (ROOT / "build.sh").read_text()
    assert "--offline) export QUORATE_OFFLINE=1" in text and "QUORATE_OFFLINE" in text.split("for v in", 1)[1]
