"""AI driver packs (S7): the manifest, its checks (a tampered, missing, extra or escaping file; signatures with the
system OpenSSL), finding packs on a USB drive, importing one, build/driver-pack.sh's dry run and the edition
fragment that puts a pack on the offline image."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import subprocess

import pytest

from ai_driver_fixtures import machine, make_pack
from coretools import ROOT
from quorate.engine import Engine
from quorate.modules import ai_drivers as ad

HAVE_OPENSSL = shutil.which("openssl") is not None


def test_a_good_pack_verifies(tmp_path):
    pack = make_pack(tmp_path / "p", "fedora", "x86_64", ["xrt"])
    report = ad.verify_pack(pack, strict=True)
    assert report["ok"] and report["files"] == 3 and report["signed"] is None
    man = json.loads((pack / ad.MANIFEST).read_text())
    assert man["schema"] == ad.PACK_SCHEMA and all(len(f["sha256"]) == 64 for f in man["files"])


@pytest.mark.parametrize("damage,problem", [
    (lambda p: (p / "rpms/xrt-2.25.0-2.fc45.x86_64.rpm").write_bytes(b"fake RPM\n"), "checksum does not match"),
    (lambda p: (p / "rpms/xrt-2.25.0-2.fc45.x86_64.rpm").write_bytes(b"a longer fake rpm\n"), "wrong size"),
    (lambda p: (p / "rpms/xrt-2.25.0-2.fc45.x86_64.rpm").unlink(), "missing"),
    (lambda p: (p / "rpms/evil.rpm").write_bytes(b"x"), "not in the manifest"),
])
def test_a_tampered_pack_is_refused(tmp_path, damage, problem):
    pack = make_pack(tmp_path / "p", "fedora", "x86_64", ["xrt"])
    damage(pack)
    report = ad.verify_pack(pack, strict=True)
    assert not report["ok"] and any(problem in p for p in report["problems"]), report["problems"]


def test_a_manifest_cannot_point_outside_the_pack(tmp_path):
    pack = make_pack(tmp_path / "p", "fedora", "x86_64", ["xrt"])
    man = json.loads((pack / ad.MANIFEST).read_text())
    man["files"].append({"path": "../../etc/shadow", "size": 1, "sha256": "0" * 64})
    man["files"].append({"path": "/etc/passwd", "size": 1, "sha256": "0" * 64})
    (pack / ad.MANIFEST).write_text(json.dumps(man))
    report = ad.verify_pack(pack)
    assert sum("outside the pack" in p for p in report["problems"]) == 2


def test_not_a_pack(tmp_path):
    assert not ad.verify_pack(tmp_path)["ok"]
    (tmp_path / ad.MANIFEST).write_text('{"schema": "other"}')
    report = ad.verify_pack(tmp_path)
    assert not report["ok"] and any("schema" in p for p in report["problems"])


@pytest.mark.skipif(not HAVE_OPENSSL, reason="needs openssl")
def test_signatures(tmp_path):
    pack = make_pack(tmp_path / "p", "el", "x86_64", ["xrt"], release="10.3")
    keys = tmp_path / "keys"
    keys.mkdir()
    for name in ("good", "other"):
        subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-384",
                        "-out", str(tmp_path / f"{name}.key")], check=True, capture_output=True)
    subprocess.run(["openssl", "pkey", "-in", str(tmp_path / "good.key"), "-pubout", "-out", str(keys / "good.pem")],
                   check=True, capture_output=True)
    assert not ad.verify_pack(pack, keys_dir=keys, require_signature=True)["ok"]          # DOD: unsigned refused
    subprocess.run(["openssl", "dgst", "-sha384", "-sign", str(tmp_path / "good.key"), "-out",
                    str(pack / (ad.MANIFEST + ".sig")), str(pack / ad.MANIFEST)], check=True, capture_output=True)
    report = ad.verify_pack(pack, keys_dir=keys, require_signature=True, strict=True)
    assert report["ok"] and report["signed"] is True
    # signed by a key nobody trusts
    subprocess.run(["openssl", "dgst", "-sha384", "-sign", str(tmp_path / "other.key"), "-out",
                    str(pack / (ad.MANIFEST + ".sig")), str(pack / ad.MANIFEST)], check=True, capture_output=True)
    report = ad.verify_pack(pack, keys_dir=keys)
    assert not report["ok"] and report["signed"] is False
    # a manifest changed after signing (e.g. a checksum swapped to match a replaced file)
    subprocess.run(["openssl", "dgst", "-sha384", "-sign", str(tmp_path / "good.key"), "-out",
                    str(pack / (ad.MANIFEST + ".sig")), str(pack / ad.MANIFEST)], check=True, capture_output=True)
    man = json.loads((pack / ad.MANIFEST).read_text())
    man["id"] = "changed"
    (pack / ad.MANIFEST).write_text(json.dumps(man))
    assert ad.verify_pack(pack, keys_dir=keys)["signed"] is False


def test_packs_are_found_on_a_usb_drive_and_imported(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    make_pack(tmp_path / "run/media/admin/QDRIVERS/quorate-driver-pack", "fedora", "x86_64", ["xrt", "rocm"])
    found = ad.find_packs(ctx)
    assert [p["summary"]["path"] for p in found] == ["/run/media/admin/QDRIVERS/quorate-driver-pack"]
    assert found[0]["summary"]["components"] == ["xrt", "rocm"] and not found[0]["summary"]["installed"]
    assert ad.pack_for(ctx, "xrt", found) and not ad.pack_for(ctx, "nvidia-driver", found)
    result = Engine(ctx).action("ai-drivers", "import_pack", {"path": "/run/media/admin/QDRIVERS/quorate-driver-pack"})
    assert result["ok"], result
    dest = tmp_path / "var/lib/quorate/driver-packs/fedora45-x86_64-test"
    assert (dest / ad.MANIFEST).is_file() and ad.verify_pack(dest)["ok"]
    assert any(p["summary"]["installed"] for p in ad.find_packs(ctx))
    # the plan now knows xrt can come from it
    plan = ad.make_plan(ctx)
    assert {c["id"]: c for c in plan["components"]}["xrt"]["offline"] is True


def test_a_pack_for_another_base_is_not_imported(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    make_pack(tmp_path / "media/USB/quorate-driver-pack", "el", "x86_64", ["xrt"], release="10.3")
    result = Engine(ctx).action("ai-drivers", "import_pack", {"path": "/media/USB/quorate-driver-pack"})
    assert not result["ok"] and "for el x86_64" in result["message"]
    assert ad.pack_for(ctx, "xrt") is None


def test_dod_imports_signed_packs_only(tmp_path):
    ctx = machine(tmp_path, "strix", "el", "dod-server")
    make_pack(tmp_path / "run/media/admin/Q/quorate-driver-pack", "el", "x86_64", ["xrt"], release="10.3")
    result = Engine(ctx).action("ai-drivers", "import_pack", {"path": "/run/media/admin/Q/quorate-driver-pack"})
    assert not result["ok"] and "not signed" in result["message"]


def test_the_manifest_cli(tmp_path):
    folder = tmp_path / "pack"
    (folder / "rpms").mkdir(parents=True)
    (folder / "rpms/a.rpm").write_bytes(b"a")
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"id": "t", "base": "fedora", "release": "45", "arch": "x86_64"}))
    env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}
    r = subprocess.run(["python3", "-m", "quorate.modules.ai_drivers", "manifest", str(folder), str(meta)],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert (folder / "SHA256SUMS").read_text().endswith("  rpms/a.rpm\n")
    r = subprocess.run(["python3", "-m", "quorate.modules.ai_drivers", "verify", str(folder), "--strict"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0 and json.loads(r.stdout)["ok"]
    (folder / "rpms/a.rpm").write_bytes(b"b")
    r = subprocess.run(["python3", "-m", "quorate.modules.ai_drivers", "verify", str(folder)], capture_output=True,
                       text=True, env=env)
    assert r.returncode == 1


@pytest.mark.parametrize("args,expect", [
    (["--base", "el", "--profile", "amd-halo"], ["rocm-hip", "[repo epel", "amdxdna: AMD's xdna-driver",
                                                  "XRT: rebuilt"]),
    (["--base", "el", "--profile", "amd-halo", "--rocm-source", "amd"], ["amdrocm10.2-gfx1151", "AMD ROCm 10.2"]),
    # NVIDIA's driver is in by default (Jim, 26 Nov: unmodified, with its licence text); --no-nvidia leaves it out
    (["--base", "fedora", "--profile", "nvidia"], ["RPM Fusion free + nonfree", "rpms/NVIDIA-LICENSE.txt",
                                                   "nvidia-container-toolkit"]),
    (["--base", "fedora", "--profile", "nvidia", "--no-nvidia"], ["left out: --no-nvidia", "nvidia-container-toolkit"]),
    (["--base", "el", "--profile", "amd-halo,nvidia"], ["rocm-hip", "AlmaLinux NVIDIA", "amd-halo+nvidia"]),
    (["--profile", "windows"], ["lemonade-server-minimal.msi", "nginx for Windows 1.30.8"]),
])
def test_driver_pack_script_dry_run(tmp_path, args, expect):
    r = subprocess.run(["bash", str(ROOT / "build/driver-pack.sh"), *args, "--dry-run", "--out", str(tmp_path / "o")],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    for text in expect:
        assert text in r.stdout, (text, r.stdout)
    assert "Dry run: nothing downloaded" in r.stdout and not (tmp_path / "o").exists()
    if "--no-nvidia" not in args:
        assert "left out" not in r.stdout
    else:
        assert "RPM Fusion" not in r.stdout


def _editions():
    loader = importlib.machinery.SourceFileLoader("quorate_editions_s7", str(ROOT / "build/editions.py"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_the_fragment_is_valid_and_in_step_with_the_catalog():
    ed = _editions()
    frag = ed.load_fragment("ai-drivers", ROOT)
    known = ed.known_tags(ROOT)
    for key in ed.FRAGMENT_LIST_KEYS:
        ed.selected(frag.get(key), {"common", "fedora", "x86_64", "offline"}, key, known)
    post = ed.selected(frag.get("kickstart_post_nochroot"), {"common", "offline"}, "post", known, text=True)
    assert "/var/lib/quorate/driver-packs/image" in post
    assert ed.selected(frag.get("kickstart_post_nochroot"), {"common", "online"}, "post", known, text=True) == ""
    for selector, base, arch in (("fedora+x86_64", "fedora", "x86_64"), ("el+x86_64", "el", "x86_64"),
                                 ("aarch64", "fedora", "aarch64")):
        want: list[str] = []
        profiles = ("amd-halo", "nvidia") if arch == "x86_64" else ("nvidia-gb10",)
        for profile in profiles:
            for cid, c in ad.catalog_for(base, profile).items():
                if cid != "nvidia-driver":
                    want += [p for p in c["packages"] if p not in want]
        assert sorted(frag["x-collect"][selector]) == sorted(want), selector
    assert frag["x-collect-nvidia"]["el"] == ad.CATALOG["nvidia-driver"]["packages"]["el"]
    assert frag["x-collect-nvidia"]["fedora"] == ad.CATALOG["nvidia-driver"]["packages"]["fedora"]


def test_the_fragment_merges_into_an_edition(tmp_path):
    ed = _editions()
    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "editions", repo / "editions")
    (repo / "VERSION").write_text((ROOT / "VERSION").read_text())
    for name in ("consumer-server", "dod-server"):
        path = repo / "editions" / f"{name}.yaml"
        path.write_text(path.read_text().replace("  - ai                       # S3", "  - ai\n  - ai-drivers"))
    plan = ed.merge("dod-server", "x86_64", offline=True, allow_missing=True, root=repo)
    assert {"quorate-ai-worker", "amd-gpu-firmware", "mesa-vulkan-drivers"} <= set(plan["packages"])
    assert any(name == "ai-drivers" for name, _ in plan.get("posts_nochroot", [])) or "ai-drivers" in plan["fragments"]
    plan = ed.merge("consumer-server", "aarch64", offline=False, allow_missing=True, root=repo)
    assert "amd-gpu-firmware" not in plan["packages"] and "quorate-ai-worker" in plan["packages"]


def test_nvidias_driver_goes_on_the_offline_media_with_its_licence():
    """Jim, 26 Nov: NVIDIA's driver unmodified on the offline images where NVIDIA applies (consumer x86_64, GB10
    aarch64), its licence alongside and copied to the installed system."""
    import yaml
    from coretools import ROOT
    frag = yaml.safe_load((ROOT / "editions/fragments/ai-drivers.yaml").read_text())
    pack = frag["x-driver-pack"]
    assert pack["consumer+x86_64"] == {"profiles": ["amd-halo", "nvidia"], "include_nvidia": True}
    assert pack["aarch64"]["include_nvidia"] is True and pack["dod+x86_64"]["include_nvidia"] is False
    assert "LICENSES/NVIDIA-LICENSE.txt" in pack["licence_files"]
    post = frag["kickstart_post_nochroot"]["offline"]
    assert "usr/share/licenses/quorate-driver-pack/NVIDIA-LICENSE.txt" in post
    gb10 = yaml.safe_load((ROOT / "editions/fragments/gb10.yaml").read_text())
    assert gb10["x-gb10-repo"]["offline"]["bundle_nvidia"] is True
    assert "usr/share/licenses/quorate-gb10/" in gb10["kickstart_post_nochroot"]
