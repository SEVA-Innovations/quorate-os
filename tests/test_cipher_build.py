"""The build side of CIPHER: rpms/quorate-cipher.spec (the kit as a package, also without a kit), the cipher fragment,
build/cipher-images.sh (dry runs only: building CIPHER's images is far too big for a test) and the image manifest the
offline build reads."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from ciphertools import make_kit

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "rpms/quorate-cipher.spec"
SCRIPT = ROOT / "build/cipher-images.sh"


def load(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ed = load(ROOT / "build/editions.py", "quorate_editions_cipher")
oi = load(ROOT / "build/offline-images.py", "quorate_offline_images_cipher")


def test_the_spec_packages_whatever_kit_is_in_src_cipher_kit():
    text = SPEC.read_text()
    assert ed.spec_sources(SPEC) == ["src/cipher"]
    assert "%if \"%{kitversion}\" != \"\"" in text and "CIPHER-%{kitversion}.zip" in text
    assert "License:        LicenseRef-SEVA-Innovations-Proprietary" in text and "never publish" in text
    assert (ROOT / "src/cipher/kit/.gitignore").read_text().strip().endswith("*.zip")
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "src/cipher"], capture_output=True, text=True).stdout
    assert ".zip" not in tracked                                     # never committed


@pytest.mark.skipif(shutil.which("rpmbuild") is None, reason="needs rpmbuild")
@pytest.mark.parametrize("with_kit", [False, True])
def test_the_spec_builds_with_and_without_a_kit(tmp_path, with_kit):
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "src/cipher", repo / "src/cipher", ignore=shutil.ignore_patterns("*.zip"))
    if with_kit:
        make_kit(repo / "src/cipher/kit/CIPHER-0.20.1.zip")
    top = tmp_path / "top"
    (top / "SOURCES").mkdir(parents=True)
    ed.spec_tar(SPEC, top / "SOURCES", root=repo)
    out = subprocess.run(["rpmbuild", "--quiet", "--define", f"_topdir {top}", "-bb", str(SPEC)],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    rpms = list(top.glob("RPMS/noarch/quorate-cipher-*.rpm"))
    assert len(rpms) == 1 and ("0.20.1" in rpms[0].name) is with_kit
    files = subprocess.run(["rpm", "-qlp", str(rpms[0])], capture_output=True, text=True).stdout.split()
    assert "/usr/share/quorate/cipher/README.md" in files
    assert ("/usr/share/quorate/cipher/CIPHER-0.20.1.zip" in files) is with_kit


def test_the_spec_tar_carries_the_kit(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "src/cipher", repo / "src/cipher", ignore=shutil.ignore_patterns("*.zip"))
    make_kit(repo / "src/cipher/kit/CIPHER-0.20.1.zip")
    target, _ = ed.spec_tar(SPEC, tmp_path, root=repo)
    with tarfile.open(target) as tar:
        assert "src/cipher/kit/CIPHER-0.20.1.zip" in tar.getnames()


def test_dod_offline_images_carry_cipher_and_consumer_ones_do_not():
    for edition, has in (("dod-server", True), ("dod-desktop", True), ("consumer-server", False)):
        plan = ed.merge(edition, "x86_64", True, allow_missing=True)
        refs = [r for r, _, _ in ed.offline_images(plan)]
        assert ("cipher-api:0.20.1" in refs) is has, edition
        assert ("quorate-cipher" in plan["packages"]) is has, edition
    plan = ed.merge("dod-server", "aarch64", True, allow_missing=True)
    assert "cipher-models:0.20.1" in [r for r, _, _ in ed.offline_images(plan)]
    online = ed.merge("dod-server", "x86_64", False, allow_missing=True)
    assert "cipher" in online["stacks"]                              # only the offline build fetches images


def run_script(tmp_path, *args, out=None):
    env = dict(os.environ, QUORATE_OUT=str(out or tmp_path / "out"))
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=120)


def test_the_build_helper_dry_run_names_the_archives_the_offline_build_looks_for(tmp_path):
    kit = make_kit(tmp_path / "CIPHER-0.20.1.zip")
    res = run_script(tmp_path, "--kit", str(kit), "--arch", "x86_64", "--dry-run")
    assert res.returncode == 0, res.stderr
    out = res.stdout
    assert "CIPHER 0.20.1 for x86_64 (cpu)" in out
    assert "docker compose -f docker-compose.yml -f docker-compose.local.yml build" in out
    for ref in oi.compose_images(ROOT / "src/stacks/cipher/compose.yaml"):
        assert f"docker save {ref} | zstd -T0 -6 > {tmp_path}/out/image-cache-x86_64/{oi.archive_name(ref)}" in out
    assert not (tmp_path / "out").exists()                           # a dry run writes nothing
    gb10 = run_script(tmp_path, "--kit", str(kit), "--arch", "aarch64", "--dry-run").stdout
    assert "(nvidia)" in gb10 and "docker-compose.local.gpu-arm64.yml" in gb10 and "faster-whisper-large-v3" in gb10


def test_the_build_helper_refuses_a_kit_of_another_version(tmp_path):
    kit = make_kit(tmp_path / "CIPHER-0.21.0.zip", version="0.21.0")
    res = run_script(tmp_path, "--kit", str(kit), "--dry-run")
    assert res.returncode != 0 and "names cipher-setup:0.20.1, the kit is 0.21.0" in res.stderr
    bad = tmp_path / "notes.zip"
    bad.write_bytes(b"PK\x05\x06" + b"\0" * 18)
    res = run_script(tmp_path, "--kit", str(bad), "--dry-run")
    assert res.returncode != 0 and "not a CIPHER kit" in res.stderr
    assert run_script(tmp_path).returncode != 0


def test_the_kit_only_mode_needs_no_docker(tmp_path):
    kit = make_kit(tmp_path / "CIPHER-0.20.1.zip")
    res = run_script(tmp_path, "--kit", str(kit), "--no-images", "--dry-run")
    assert res.returncode == 0 and "quorate-cipher 0.20.1" in res.stdout and "docker" not in res.stdout
