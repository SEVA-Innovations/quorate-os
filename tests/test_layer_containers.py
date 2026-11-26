"""The quorate-layer .deb in real Ubuntu 24.04 containers (build/layer/test-in-containers.sh): a full install with a
fake CIPHER on port 80 (amd64), and the arm64 package set under emulation. Slow (minutes) and needs Docker and the
internet: only with QUORATE_CONTAINER_TESTS=1 (QUORATE_CONTAINER_ARCHES="amd64 arm64" by default)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.environ.get("QUORATE_CONTAINER_TESTS") != "1", reason="set QUORATE_CONTAINER_TESTS=1")
def test_layer_in_ubuntu_containers(tmp_path):
    arches = os.environ.get("QUORATE_CONTAINER_ARCHES", "amd64 arm64").split()
    proc = subprocess.run(["bash", str(ROOT / "build/layer/test-in-containers.sh"), *arches], capture_output=True,
                          text=True, env=dict(os.environ, QUORATE_OUT=str(tmp_path)), timeout=7200)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
    for arch in arches:
        assert "ALL PASSED" in (tmp_path / f"logs/layer-container-{arch}.log").read_text()
