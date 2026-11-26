"""The quorate-layer .deb (build/layer/build.sh): self-contained, architecture all, only files (no changes on
install), and none of the files that would change DGX OS's own setup (Docker's settings, the watchdog, firstboot).
Container runs of the package (Ubuntu 24.04 amd64, and arm64 under emulation): build/layer/test-in-containers.sh,
run by test_layer_containers.py when QUORATE_CONTAINER_TESTS=1."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("dpkg-deb") is None, reason="dpkg-deb is not installed here")


@pytest.fixture(scope="module")
def deb(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("deb")
    subprocess.run(["bash", str(ROOT / "build/layer/build.sh")], check=True, capture_output=True,
                   env=dict(os.environ, QUORATE_OUT=str(out)))
    version = (ROOT / "VERSION").read_text().strip()
    path = out / f"quorate-layer_{version}_all.deb"
    assert path.is_file() and (out / f"{path.name}.sha256").is_file()
    return path


def contents(deb: Path) -> list[str]:
    out = subprocess.run(["dpkg-deb", "-c", str(deb)], check=True, capture_output=True, text=True).stdout
    return [line.split()[5].lstrip(".") for line in out.splitlines()]


def test_control(deb):
    info = subprocess.run(["dpkg-deb", "-f", str(deb), "Package", "Architecture", "Depends", "Version"],
                          check=True, capture_output=True, text=True).stdout
    assert "Package: quorate-layer" in info and "Architecture: all" in info
    assert "Depends: python3 (>= 3.9)" in info
    # Installing the package must not pull Cockpit/nginx: nginx would start on port 80 at once (CIPHER's).
    assert "nginx" not in info and "cockpit" not in info


def test_self_contained(deb):
    files = contents(deb)
    for needed in ("/usr/sbin/quorate-layer", "/usr/lib/quorate/layer/quorate_layer/layer.py",
                   "/usr/lib/quorate/python/quorate/engine.py", "/usr/lib/quorate/python/quorate/ufw.py",
                   "/usr/lib/quorate/python/quorate/modules/gateway.py", "/usr/libexec/quorate/quorate-setup",
                   "/usr/libexec/quorate/quorate-heal", "/usr/share/cockpit/quorate/manifest.json",
                   "/usr/share/cockpit/branding/quorate/branding.css", "/usr/share/quorate/stacks/core/compose.yaml",
                   "/usr/share/quorate/firewalld/quorate.xml", "/usr/lib/systemd/system/quorate-heal.timer",
                   "/usr/lib/tmpfiles.d/quorate.conf", "/usr/share/doc/quorate-layer/README.md",
                   "/usr/share/quorate/VERSION"):
        assert needed in files, needed


def test_nothing_that_changes_dgx_os(deb):
    files = contents(deb)
    assert not [f for f in files if f.startswith("/etc/")]             # every /etc change is made (and undone) by
    for banned in ("quorate-firstboot", "docker.service.d", "daemon.json", "watchdog", "sysctl.d", "journald",
                   "__pycache__", ".pyc", "yum.repos.d"):
        assert not [f for f in files if banned in f], banned


def test_maintainer_scripts(deb, tmp_path):
    subprocess.run(["dpkg-deb", "-e", str(deb), str(tmp_path)], check=True)
    for name in ("postinst", "prerm", "postrm"):
        script = tmp_path / name
        assert script.stat().st_mode & 0o111
        subprocess.run(["sh", "-n", str(script)], check=True)
    assert "quorate-layer uninstall --yes" in (tmp_path / "prerm").read_text()
    assert "apt-get" not in (tmp_path / "postinst").read_text()
