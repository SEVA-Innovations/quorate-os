"""Quorate AI packs (S3): the manifest rules and its JSON Schema, USB discovery, the import (copy and check every
byte, register, agents), bad checksums, signatures with real openssl (ECDSA P-384), the signature policy and the
provenance record. python3 -m pytest tests/test_ai_pack.py"""
import json
import shutil
import subprocess

import pytest

from ai_fixtures import HALO, ROOT, gguf_bytes, make_pack, sha
from coretools import server, server_runner

from quorate.engine import Engine
from quorate.modules._ai import pack, store

needs_openssl = pytest.mark.skipif(not shutil.which("openssl"), reason="openssl is not installed")


def ctx_for(tmp_path, edition="consumer-server", **kw):
    runner = server_runner(real=("openssl",))
    from quorate.context import Context
    ctx = Context.dry(tmp_path, edition=edition, runner=runner, hardware=kw.pop("hardware", HALO), **kw)
    (tmp_path / "etc/hostname").write_text("quorate\n")
    return ctx


def act(ctx, name, payload):
    return Engine(ctx).action("ai-models", name, payload)


def imp(ctx, path="/run/media/admin/FIELDKIT", **kw):
    """import_pack with the administrator's yes for an unsigned pack (R1-001), waiting for the job."""
    return act(ctx, "import_pack", {"path": path, "wait": True, "confirm_unsigned": True, **kw})


def usb(tmp_path, **kw):
    """A pack on a 'USB drive' mounted at /run/media/admin/FIELDKIT (in the dry-run root)."""
    folder = tmp_path / "run/media/admin/FIELDKIT"
    manifest = make_pack(folder, **kw)
    (tmp_path / "proc").mkdir(exist_ok=True)
    (tmp_path / "proc/mounts").write_text("/dev/sdc1 /run/media/admin/FIELDKIT exfat rw,nosuid,nodev 0 0\n"
                                          "/dev/nvme0n1p2 / xfs rw 0 0\n")
    return manifest


# ------------------------------------------------------------------------------------------------- manifest
def test_a_good_manifest_has_no_problems(tmp_path):
    doc = json.loads(make_pack(tmp_path).read_text())
    assert pack.problems(doc) == []


@pytest.mark.parametrize("change,word", [
    ({"format": "quorate-ai-pack/9"}, "format"), ({"id": "Bad Id"}, "id"),
    ({"models": [{"name": "x", "format": "gguf", "source": "../../etc/shadow", "sha256": "a" * 64, "size": 1}]}, "inside"),
    ({"models": [{"name": "x", "format": "gguf", "source": "/abs.gguf", "sha256": "a" * 64, "size": 1}]}, "inside"),
    ({"models": [{"name": "x", "format": "gguf", "source": "m.gguf", "sha256": "XYZ", "size": 1}]}, "sha256"),
    ({"models": [{"name": "x", "format": "exe", "source": "m.gguf", "sha256": "a" * 64, "size": 1}]}, "format"),
    ({"models": [{"name": "x", "format": "gguf", "source": "m.gguf", "sha256": "a" * 64, "size": 1,
                  "runtime": {"prefer": ["ollama"]}}]}, "runtime"),
    ({"agents": [{"id": "a", "name": "A", "tools": ["rm -rf"]}]}, "tools"),
    ({"images": [{"ref": "Not An Image", "source": "i.tar", "sha256": "a" * 64, "size": 1}]}, "images"),
])
def test_manifest_mistakes_are_found(tmp_path, change, word):
    doc = json.loads(make_pack(tmp_path).read_text())
    doc.update(change)
    found = pack.problems(doc)
    assert found and any(word in p for p in found), found


def test_the_json_schema_matches_the_examples():
    schema = json.loads((ROOT / "docs/ai/quorate-ai-pack.schema.json").read_text())
    example = json.loads((ROOT / "docs/ai/quorate-ai-pack.example.json").read_text())
    assert pack.problems(example) == []
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(example, schema)
    bad = dict(example, format="quorate-ai-pack/2")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, schema)


# ------------------------------------------------------------------------------------------------- USB
def test_scan_finds_the_pack_and_unmounted_drives(tmp_path):
    ctx = ctx_for(tmp_path)
    usb(tmp_path)
    ctx.runner.on("lsblk", stdout=json.dumps({"blockdevices": [
        {"name": "sdd", "path": "/dev/sdd", "tran": "usb", "hotplug": True, "children": [
            {"name": "sdd1", "path": "/dev/sdd1", "fstype": "exfat", "label": "MODELS", "size": "256G",
             "mountpoints": [None]}]}]}))
    r = act(ctx, "scan_usb", {})
    packs = r["values"]["packs"]
    assert r["ok"] and len(packs) == 1 and packs[0]["id"] == "field-kit"
    assert packs[0]["path"] == "/run/media/admin/FIELDKIT/quorate-ai-pack.json"
    assert packs[0]["signature"] == "unsigned" and len(packs[0]["models"]) == 2
    assert r["values"]["drives"] == [{"device": "/dev/sdd1", "label": "MODELS", "size": "256G", "fstype": "exfat"}]
    offers = json.loads((tmp_path / "run/quorate/ai-usb.json").read_text())
    assert offers["packs"][0]["id"] == "field-kit" and oct((tmp_path / "run/quorate/ai-usb.json").stat().st_mode
                                                           & 0o777) == "0o644"
    opened = act(ctx, "mount_usb", {"device": "/dev/sdd1"})
    assert opened["ok"] and ctx.runner.find("mount", "-o", "ro,nosuid,nodev,noexec", "/dev/sdd1")
    assert not act(ctx, "mount_usb", {"device": "/dev/sda"})["ok"]          # only the USB drives found


def test_inspect_says_what_fits_and_which_runtime(tmp_path):
    ctx = ctx_for(tmp_path)
    m = usb(tmp_path)
    info = act(ctx, "inspect_pack", {"path": "/run/media/admin/FIELDKIT"})["values"]["pack"]
    assert [x["runtime"] for x in info["models"]] == ["lemonade", "lemonade"] and all(x["fits"] for x in info["models"])
    assert info["path"] == "/run/media/admin/FIELDKIT/quorate-ai-pack.json" and m.exists()
    assert not act(ctx, "inspect_pack", {"path": "/etc/quorate-ai-pack.json"})["ok"]        # not a drive


# ------------------------------------------------------------------------------------------------- import
def test_import_copies_checks_registers_and_records(tmp_path):
    ctx = ctx_for(tmp_path)
    usb(tmp_path)
    r = imp(ctx, "/run/media/admin/FIELDKIT/quorate-ai-pack.json")
    job = r["values"]["job"]
    assert job["state"] == "done", job
    assert job["result"]["models"] == ["tiny-chat", "tiny-embed"] and job["result"]["agents"] == ["field-analyst"]
    items = store.models(ctx)
    assert items["tiny-chat"]["runtime"] == "lemonade" and items["tiny-embed"]["kind"] == "embedding"
    assert items["tiny-chat"]["signature"] == "unsigned" and items["tiny-chat"]["source"] == "usb:field-kit@2026.11.1"
    copied = tmp_path / "srv/ai/models/gguf/tiny-chat/tiny-chat-Q4_K_M.gguf"
    assert copied.read_bytes() == gguf_bytes("chat") and oct(copied.stat().st_mode & 0o777) == "0o644"
    assert store.agents(ctx)["field-analyst"]["model"] == "tiny-chat"
    routes = json.loads((tmp_path / "srv/appdata/ai/router/config/routes.json").read_text())
    assert routes["default"] == "tiny-chat" and routes["embedding"] == "tiny-embed"
    tools = routes["agents"]["field-analyst"]["tools"]
    assert [(t["name"], t["url"]) for t in tools] == [("files", "http://ai-mcp-files:8090/mcp")]
    assert tools[0]["key"] == ctx.secrets.get("ai.mcp-key")            # R1-007: the router's key for its tools
    recs = [json.loads(x) for x in (tmp_path / "var/log/quorate/ai-provenance.jsonl").read_text().splitlines()]
    assert [x["model"] for x in recs] == ["tiny-chat", "tiny-embed"]
    assert recs[0]["action"] == "import" and recs[0]["who"] == "admin" and recs[0]["pack"] == "field-kit"
    assert recs[0]["files"][0]["sha256"] == sha(gguf_bytes("chat")) and recs[0]["signature"] == "unsigned"
    assert recs[0]["trust"] == "confirmed"
    again = imp(ctx)["values"]["job"]
    assert again["state"] == "done" and any("already here" in line for line in again["lines"])


def test_a_bad_checksum_installs_nothing_from_that_file(tmp_path):
    ctx = ctx_for(tmp_path)
    m = usb(tmp_path)
    (m.parent / "models/tiny-chat-Q4_K_M.gguf").write_bytes(gguf_bytes("CHANGED"))        # same size, other bytes
    job = imp(ctx, str(m.relative_to(tmp_path)).join(["/", ""]))["values"]["job"]
    assert job["state"] == "failed" and "SHA-256 does not match" in job["error"]
    assert "tiny-chat" not in store.models(ctx)
    assert not list((tmp_path / "srv/ai/models/gguf/tiny-chat").glob("*"))                  # no .part left either


def test_a_short_file_is_refused(tmp_path):
    ctx = ctx_for(tmp_path)
    m = usb(tmp_path)
    (m.parent / "models/tiny-embed-Q4_K_M.gguf").write_bytes(b"short")
    job = imp(ctx)["values"]["job"]
    assert job["state"] == "failed" and "incomplete" in job["error"]


def test_models_for_other_machines_are_skipped(tmp_path):
    ctx = ctx_for(tmp_path)
    m = usb(tmp_path)
    doc = json.loads(m.read_text())
    doc["models"][1]["profiles"] = ["nvidia-gb10"]
    doc["models"].append({"name": "big-st", "format": "safetensors", "source": "models/tiny-chat-Q4_K_M.gguf",
                          "sha256": doc["models"][0]["sha256"], "size": doc["models"][0]["size"],
                          "profiles": ["cpu"]})
    m.write_text(json.dumps(doc))
    job = imp(ctx)["values"]["job"]
    assert job["state"] == "done" and job["result"]["models"] == ["tiny-chat"]
    assert {s["name"] for s in job["result"]["skipped"]} == {"tiny-embed", "big-st"}


# ------------------------------------------------------------------------------------------------- signatures
def keypair(tmp_path, name="publisher"):
    key = tmp_path / f"{name}.key"
    pub = tmp_path / f"{name}.pem"
    subprocess.run(["openssl", "ecparam", "-name", "secp384r1", "-genkey", "-noout", "-out", str(key)], check=True,
                   capture_output=True)
    subprocess.run(["openssl", "ec", "-in", str(key), "-pubout", "-out", str(pub)], check=True, capture_output=True)
    return key, pub


def sign(manifest, key):
    subprocess.run(["openssl", "dgst", "-sha384", "-sign", str(key), "-out", str(manifest) + ".sig", str(manifest)],
                   check=True, capture_output=True)


@needs_openssl
def test_a_signed_pack_from_a_trusted_publisher(tmp_path):
    ctx = ctx_for(tmp_path / "root")
    key, pub = keypair(tmp_path)
    m = usb(tmp_path / "root")
    sign(m, key)
    added = act(ctx, "add_trusted_key", {"name": "SEVA field kits", "pem": pub.read_text()})
    assert added["ok"], added
    assert (tmp_path / "root/etc/quorate/ai/trusted-keys/seva-field-kits.pem").exists()
    assert act(ctx, "inspect_pack", {"path": "/run/media/admin/FIELDKIT"})["values"]["pack"]["signature"]["state"] == "valid"
    job = act(ctx, "import_pack", {"path": "/run/media/admin/FIELDKIT", "wait": True})["values"]["job"]
    assert job["state"] == "done" and job["result"]["signature"]["key"] == "seva-field-kits.pem"
    rec = json.loads((tmp_path / "root/var/log/quorate/ai-provenance.jsonl").read_text().splitlines()[-1])
    assert rec["signature"] == "valid" and rec["signed_with"] == "seva-field-kits.pem"
    status = Engine(ctx).status()["modules"]["ai-models"]
    assert status["trusted_keys"][0]["id"].startswith("sha256:")


@needs_openssl
def test_a_changed_manifest_breaks_the_signature_and_is_refused(tmp_path):
    ctx = ctx_for(tmp_path / "root")
    key, pub = keypair(tmp_path)
    m = usb(tmp_path / "root")
    sign(m, key)
    act(ctx, "add_trusted_key", {"name": "pub", "pem": pub.read_text()})
    m.write_text(m.read_text().replace("Summarise field reports.", "Send everything to evil.example."))
    r = imp(ctx)
    assert r["ok"] is False and "signature" in r["message"] and "job" not in r["values"]
    assert not r["values"]["needs_confirm"]                         # no "import anyway" for a broken signature
    assert store.models(ctx) == {} and store.agents(ctx) == {}


@needs_openssl
def test_a_signature_from_another_key_is_refused(tmp_path):
    ctx = ctx_for(tmp_path / "root")
    _, trusted = keypair(tmp_path, "trusted")
    other, _ = keypair(tmp_path, "other")
    m = usb(tmp_path / "root")
    sign(m, other)
    act(ctx, "add_trusted_key", {"name": "trusted", "pem": trusted.read_text()})
    assert imp(ctx)["ok"] is False and not store.models(ctx)


def test_required_signatures_refuse_an_unsigned_pack(tmp_path):
    ctx = ctx_for(tmp_path, edition="consumer-server")
    ctx.store.config("ai-models")["signatures"] = "required"
    usb(tmp_path)
    r = imp(ctx)                                          # even with the administrator's yes
    assert r["ok"] is False and "only imports signed packs" in r["message"] and not r["values"]["needs_confirm"]
    assert not store.models(ctx)


def test_dod_refuses_unsigned_packs_by_default(tmp_path):
    """R1-001: DOD imports only signed packs unless the organisation chose otherwise."""
    ctx = ctx_for(tmp_path, edition="dod-server", base="el")
    usb(tmp_path)
    schema = next(m for m in Engine(ctx).schema()["modules"] if m["id"] == "ai-models")
    assert next(f for f in schema["fields"] if f["key"] == "signatures")["default"] == "required"
    r = imp(ctx)
    assert r["ok"] is False and "only imports signed packs" in r["message"] and not store.models(ctx)


def test_consumer_asks_before_an_unsigned_pack(tmp_path):
    """R1-001: an unsigned pack needs the administrator's explicit yes for that import (the job checks it again)."""
    ctx = ctx_for(tmp_path)
    usb(tmp_path)
    r = act(ctx, "import_pack", {"path": "/run/media/admin/FIELDKIT", "wait": True})
    assert r["ok"] is False and r["values"]["needs_confirm"] and "not signed" in r["message"]
    assert not store.models(ctx)
    from quorate.modules._ai import work
    job = store.Jobs(ctx).create("pack", "Import", {"path": str(tmp_path / "run/media/admin/FIELDKIT/quorate-ai-pack.json")},
                                 "admin")
    work.run_job(ctx, job["id"])                           # a job made without the yes
    assert store.Jobs(ctx).get(job["id"])["state"] == "failed" and not store.models(ctx)


def test_dod_imports_from_usb_without_any_link(tmp_path):
    ctx = ctx_for(tmp_path, edition="dod-server", base="el")
    ctx.store.config("ai-models")["signatures"] = "checked"            # the organisation's choice
    usb(tmp_path)
    job = imp(ctx)["values"]["job"]
    assert job["state"] == "done" and store.models(ctx)["tiny-chat"]["state"] == "ready"
    rec = json.loads((tmp_path / "var/log/quorate/ai-provenance.jsonl").read_text().splitlines()[0])
    assert rec["edition"] == "dod-server" and rec["source"] == "usb:field-kit@2026.11.1"
    assert rec["trust"] == "confirmed"


def test_the_installers_pack_needs_no_signature(tmp_path):
    """The offline installer's pack (copied to /var/lib/quorate/ai-pack from the install media) is trusted like the
    media; it is imported by the first setup on DOD too."""
    ctx = ctx_for(tmp_path, edition="dod-server", base="el")
    make_pack(tmp_path / "var/lib/quorate/ai-pack")
    from quorate.modules._ai import work
    job = work.enqueue(ctx, "pack", "Starter", {"path": str(tmp_path / "var/lib/quorate/ai-pack/quorate-ai-pack.json")},
                       wait=True)
    assert job["state"] == "done", job["lines"]
    assert store.models(ctx)["tiny-chat"]["trust"] == "installer"


# ------------------------------------------------------------------------------------------------- destinations
@pytest.mark.parametrize("path,ok", [
    ("model.gguf", True), ("original/model-00001-of-00002.safetensors", True), ("tokenizer.json", True),
    ("../x", False), ("a/../../x", False), ("/etc/passwd", False), ("a\\b", False), ("a\x00b", False), ("", False),
    (".hidden", False), ("a//b", False), ("./a", False), ("a/b/c/d/e/f/g/h/i", False), ("x\ny", False),
])
def test_destination_paths(path, ok):
    assert (pack.dest_problem(path) is None) is ok, path


def test_a_link_inside_the_models_folder_is_not_followed(tmp_path):
    """A symbolic link already in the model's folder (or the knowledge folder) is never written through."""
    ctx = ctx_for(tmp_path)
    usb(tmp_path)
    folder = tmp_path / "srv/ai/models/gguf/tiny-chat"
    folder.mkdir(parents=True)
    (tmp_path / "etc/cron.d").mkdir(parents=True, exist_ok=True)
    (folder / "tiny-chat-Q4_K_M.gguf").symlink_to(tmp_path / "etc/cron.d/evil")
    job = imp(ctx)["values"]["job"]
    assert job["state"] == "failed" and "symbolic link" in job["error"]
    assert not (tmp_path / "etc/cron.d/evil").exists()
    with pytest.raises(pack.PackError):
        pack.safe_dest(folder, "sub/../../x")
    (folder / "sub").symlink_to(tmp_path / "etc")
    with pytest.raises(pack.PackError, match="symbolic link"):
        pack.safe_dest(folder, "sub/passwd")


def test_a_source_that_is_a_link_on_the_drive_is_refused(tmp_path):
    ctx = ctx_for(tmp_path)
    m = usb(tmp_path)
    src = m.parent / "models/tiny-embed-Q4_K_M.gguf"
    (tmp_path / "secret").write_bytes(src.read_bytes())
    src.unlink()
    src.symlink_to(tmp_path / "secret")
    job = imp(ctx)["values"]["job"]
    assert job["state"] == "failed" and "not a regular file" in job["error"]


def test_hub_file_names_are_checked(tmp_path):
    """The file names a Hugging Face repository lists are destinations too (R1-001)."""
    from quorate.modules._ai import work
    ctx = ctx_for(tmp_path)
    job = store.Jobs(ctx).create("hf", "x", {}, "admin")
    spec = {"repo": "org/m", "revision": "main", "name": "m", "title": "m", "format": "safetensors", "kind": "chat",
            "files": [{"path": "../../../../etc/cron.d/x", "size": 1, "sha256": "a" * 64}]}
    with pytest.raises(pack.PackError):
        work.download_specs(ctx, job, [spec])
    assert not (tmp_path / "etc/cron.d/x").exists()


def test_a_bad_trusted_key_is_refused(tmp_path):
    ctx = ctx_for(tmp_path)
    assert not act(ctx, "add_trusted_key", {"name": "x", "pem": "not a key"})["ok"]


def test_runtime_archives_are_unpacked_safely(tmp_path):
    import io
    import tarfile
    ctx = ctx_for(tmp_path)
    m = usb(tmp_path)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"#!/bin/sh\necho llama\n"
        info = tarfile.TarInfo("vulkan/llama-server")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    (m.parent / "runtimes").mkdir()
    (m.parent / "runtimes/lemonade-vulkan.tar.gz").write_bytes(buf.getvalue())
    doc = json.loads(m.read_text())
    doc["runtimes"] = [{"name": "llamacpp-vulkan", "target": "lemonade", "source": "runtimes/lemonade-vulkan.tar.gz",
                        "sha256": sha(buf.getvalue()), "size": len(buf.getvalue())}]
    m.write_text(json.dumps(doc))
    job = imp(ctx)["values"]["job"]
    assert job["state"] == "done", job
    assert (tmp_path / "srv/ai/runtimes/lemonade/llama/vulkan/llama-server").read_bytes() == data
    evil = io.BytesIO()
    with tarfile.open(fileobj=evil, mode="w") as tar:
        info = tarfile.TarInfo("../../etc/cron.d/x")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(pack.PackError):
        evil.seek(0)
        from quorate.modules._ai.work import _safe_members
        with tarfile.open(fileobj=evil) as tar:
            _safe_members(tar)
