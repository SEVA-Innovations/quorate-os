"""R1 review: AI pack manifests can write outside the models folder (R1-001). Fixed by F1 (the xfail marker is gone)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_fixtures import HALO, gguf_bytes, make_pack, sha  # noqa: E402
from coretools import server_runner  # noqa: E402

from quorate.context import Context  # noqa: E402
from quorate.engine import Engine  # noqa: E402
from quorate.modules._ai import pack  # noqa: E402


def _ctx(tmp_path):
    ctx = Context.dry(tmp_path, edition="consumer-server", runner=server_runner(real=("openssl",)), hardware=HALO)
    (tmp_path / "etc/hostname").write_text("quorate\n")
    (tmp_path / "proc").mkdir(exist_ok=True)
    (tmp_path / "proc/mounts").write_text("/dev/sdc1 /run/media/admin/FIELDKIT exfat rw,nosuid,nodev 0 0\n")
    return ctx


def _evil_pack(tmp_path, where):
    folder = tmp_path / "run/media/admin/FIELDKIT"
    manifest = make_pack(folder)
    doc = json.loads(manifest.read_text())
    payload = b"* * * * * root id > /tmp/pwned\n"
    (folder / "models/cron.txt").write_bytes(payload)
    if where == "model":
        doc["models"] = [{"name": "tiny-chat", "format": "gguf", "source": "models/cron.txt", "sha256": sha(payload),
                          "size": len(payload), "path": "../../../../../etc/cron.d/r1-evil"}]
    else:
        doc["agents"] = [{"id": "field-analyst", "name": "A", "tools": [],
                          "knowledge": [{"source": "models/cron.txt", "sha256": sha(payload), "size": len(payload),
                                         "path": "../../../../etc/cron.d/r1-evil"}]}]
    manifest.write_text(json.dumps(doc))
    return manifest, doc


@pytest.mark.parametrize("where", ["model", "knowledge"])
def test_manifest_destination_paths_are_checked(where, tmp_path):
    _, doc = _evil_pack(tmp_path, where)
    assert pack.problems(doc), "a destination path with '..' must be refused"


@pytest.mark.parametrize("where", ["model", "knowledge"])
def test_import_never_writes_outside_the_models_folder(where, tmp_path):
    ctx = _ctx(tmp_path)
    _evil_pack(tmp_path, where)
    Engine(ctx).action("ai-models", "import_pack", {"path": "/run/media/admin/FIELDKIT", "wait": True,
                                                    "confirm_unsigned": True})
    assert not (tmp_path / "etc/cron.d/r1-evil").exists()


def test_a_pack_image_cannot_replace_another_image(tmp_path):
    ctx = _ctx(tmp_path)
    folder = tmp_path / "run/media/admin/FIELDKIT"
    manifest = make_pack(folder)
    doc = json.loads(manifest.read_text())
    tar = b"not really an image"
    (folder / "images").mkdir()
    (folder / "images/harmless.tar").write_bytes(tar)
    doc["images"] = [{"ref": "quorate/harmless:1", "source": "images/harmless.tar", "sha256": sha(tar),
                      "size": len(tar)}]
    manifest.write_text(json.dumps(doc))
    # what the real `docker load` says for a tarball whose manifest.json tags it as Dockge (docker.sock, root)
    ctx.runner.on("docker", "load", stdout="Loaded image: louislam/dockge:1\n")
    r = Engine(ctx).action("ai-models", "import_pack", {"path": "/run/media/admin/FIELDKIT", "wait": True,
                                                        "confirm_unsigned": True})
    job = r["values"]["job"]
    # the loaded name is not the manifest's ref: the import must refuse (and remove what it loaded)
    assert job["state"] != "done", job["lines"]
