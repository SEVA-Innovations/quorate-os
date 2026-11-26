"""R1-002 fixed: a pack's images load only under names the pack may use (its own quorate-pack/<id>/ namespace, or a
model server's image from a signed pack), checked in the archive before `docker load` and again in what Docker says
it loaded. python3 -m pytest tests/review/test_r1_pack_images.py"""
import io
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai_fixtures import HALO, make_pack, sha  # noqa: E402
from coretools import server_runner  # noqa: E402

from quorate.context import Context  # noqa: E402
from quorate.engine import Engine  # noqa: E402
from quorate.modules._ai import store, work  # noqa: E402

FOLDER = "run/media/admin/FIELDKIT"


def ctx_for(tmp_path):
    ctx = Context.dry(tmp_path, edition="consumer-server", runner=server_runner(real=("openssl",)), hardware=HALO)
    (tmp_path / "etc/hostname").write_text("quorate\n")
    (tmp_path / "proc").mkdir(exist_ok=True)
    (tmp_path / "proc/mounts").write_text(f"/dev/sdc1 /{FOLDER} exfat rw 0 0\n")
    return ctx


def saved(tags, name="manifest.json"):
    """A small `docker save`-style archive whose manifest.json names `tags`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for path, data in (("blobs/sha256/" + "1" * 64, b"{}"),
                           (name, json.dumps([{"Config": "blobs/sha256/" + "1" * 64, "RepoTags": tags,
                                               "Layers": []}]).encode())):
            info = tarfile.TarInfo(path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def pack_with(tmp_path, ref, tags):
    folder = tmp_path / FOLDER
    manifest = make_pack(folder)
    doc = json.loads(manifest.read_text())
    tar = saved(tags)
    (folder / "images").mkdir()
    (folder / "images/x.tar").write_bytes(tar)
    doc["images"] = [{"ref": ref, "source": "images/x.tar", "sha256": sha(tar), "size": len(tar)}]
    manifest.write_text(json.dumps(doc))
    return manifest


def run(ctx):
    r = Engine(ctx).action("ai-models", "import_pack", {"path": f"/{FOLDER}", "wait": True, "confirm_unsigned": True})
    return r


def test_the_packs_own_namespace_loads(tmp_path):
    ctx = ctx_for(tmp_path)
    pack_with(tmp_path, "quorate-pack/field-kit/tool:1", ["quorate-pack/field-kit/tool:1"])
    ctx.runner.on("docker", "load", stdout="Loaded image: quorate-pack/field-kit/tool:1\n")
    job = run(ctx)["values"]["job"]
    assert job["state"] == "done", job["lines"]
    assert job["result"]["images"] == ["quorate-pack/field-kit/tool:1"]


@pytest.mark.parametrize("ref", ["louislam/dockge:1", "portainer/portainer-ce:lts", "quorate/harmless:1",
                                 "quorate-pack/other-pack/tool:1", "registry.access.redhat.com/ubi10/python-312-minimal:10.3"])
def test_other_names_are_refused_before_anything_is_copied(tmp_path, ref):
    ctx = ctx_for(tmp_path)
    pack_with(tmp_path, ref, [ref])
    r = run(ctx)
    job = r["values"]["job"]
    assert job["state"] == "failed" and "Nothing was imported" in job["error"]
    assert not ctx.runner.find("docker", "load") and not store.models(ctx)


def test_an_archive_named_otherwise_than_its_ref_is_not_loaded(tmp_path):
    ctx = ctx_for(tmp_path)
    pack_with(tmp_path, "quorate-pack/field-kit/tool:1", ["louislam/dockge:1"])
    job = run(ctx)["values"]["job"]
    assert job["state"] == "failed" and "louislam/dockge:1" in job["error"]
    assert not ctx.runner.find("docker", "load")


def test_a_name_docker_reports_but_the_archive_hid_is_removed_again(tmp_path):
    ctx = ctx_for(tmp_path)
    pack_with(tmp_path, "quorate-pack/field-kit/tool:1", ["quorate-pack/field-kit/tool:1"])
    ctx.runner.on("docker", "load", stdout="Loaded image: quorate-pack/field-kit/tool:1\nLoaded image: nickfedor/watchtower:1\n")
    job = run(ctx)["values"]["job"]
    assert job["state"] == "failed" and ctx.runner.find("docker", "rmi", "--no-prune", "nickfedor/watchtower:1")


def test_a_model_servers_image_needs_a_signed_pack(tmp_path):
    ctx = ctx_for(tmp_path)
    ref = "vllm/vllm-openai:v0.34.0"
    assert work.image_problem(ctx, {"id": "field-kit"}, ref, signed=False)
    assert work.image_problem(ctx, {"id": "field-kit"}, ref, signed=True) is None
    assert work.image_problem(ctx, {"id": "field-kit"}, "louislam/dockge:1", signed=True)       # never
    assert work.image_problem(ctx, {"id": "field-kit"}, "docker.io/vllm/vllm-openai:v0.34.0", signed=True) is None


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl is not installed")
def test_a_signed_pack_brings_the_vllm_image(tmp_path):
    root = tmp_path / "root"
    ctx = ctx_for(root)
    m = pack_with(root, "vllm/vllm-openai:v0.34.0", ["vllm/vllm-openai:v0.34.0"])
    key, pub = tmp_path / "k.key", tmp_path / "k.pem"
    subprocess.run(["openssl", "ecparam", "-name", "secp384r1", "-genkey", "-noout", "-out", str(key)], check=True,
                   capture_output=True)
    subprocess.run(["openssl", "ec", "-in", str(key), "-pubout", "-out", str(pub)], check=True, capture_output=True)
    subprocess.run(["openssl", "dgst", "-sha384", "-sign", str(key), "-out", str(m) + ".sig", str(m)], check=True,
                   capture_output=True)
    assert Engine(ctx).action("ai-models", "add_trusted_key", {"name": "pub", "pem": pub.read_text()})["ok"]
    ctx.runner.on("docker", "load", stdout="Loaded image: vllm/vllm-openai:v0.34.0\n")
    job = Engine(ctx).action("ai-models", "import_pack", {"path": f"/{FOLDER}", "wait": True})["values"]["job"]
    assert job["state"] == "done", job["lines"]


def test_archive_names_reads_every_kind_of_description(tmp_path):
    p = tmp_path / "a.tar"
    p.write_bytes(saved(["x:1"]))
    assert work.archive_names(p) == ["x:1"]
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in (("repositories", json.dumps({"evil/img": {"2": "abc"}}).encode()),
                           ("index.json", json.dumps({"manifests": [{"annotations": {
                               "io.containerd.image.name": "docker.io/louislam/dockge:1"}}]}).encode())):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    p.write_bytes(buf.getvalue())
    assert set(work.archive_names(p)) == {"evil/img:2", "docker.io/louislam/dockge:1"}
    p.write_bytes(b"not a tar")
    with pytest.raises(Exception):
        work.archive_names(p)
