"""AI drivers (S7): scan and plan for the sample machines (Ryzen AI Max+ 395 / 495, GB10, an NVIDIA desktop, a
CPU-only box) on Fedora 45, AlmaLinux 10.3 and the DGX OS layer. Dry run only: nothing is installed."""
from __future__ import annotations

import pytest

from ai_driver_fixtures import components, machine
from quorate.modules import ai_drivers as ad

FEDORA_ROCM = {n: "7.2.2-4.fc45" for n in ad.CATALOG["rocm"]["packages"]["fedora"]}


def test_strix_halo_on_fedora_45(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    facts = ad.scan(ctx)
    assert facts["hardware"]["profile"] == "amd-halo" and facts["hardware"]["gfx"] == "gfx1151"
    assert facts["kernel"] == "7.3.4-300.fc45.x86_64" and facts["release"] == "45"
    amd, npu = facts["amd"], facts["npu"]
    assert amd["driver"] and amd["kfd"] and amd["firmware"] and amd["kernel_ok"] is True and not amd["rocm"]
    assert npu["loaded"] and npu["module"] and npu["fw_ok"] is True and npu["firmware"] == ["17f0_10"]
    assert not npu["xrt"] and not npu["iommu_off"]
    assert facts["memory"]["total_gb"] == 125.0 and facts["memory"]["limit_gb"] == 62.5
    plan = ad.make_plan(ctx, facts)
    c = components(plan)
    assert c["amdgpu"]["state"] == "ready"
    assert c["rocm"]["state"] == "missing" and c["rocm"]["repo"] == "fedora" and c["rocm"]["support"] == "community"
    assert "rocm-hip" in c["rocm"]["packages"] and any("Ubuntu and Windows" in n for n in c["rocm"]["notes"])
    assert c["npu-driver"]["state"] == "ready" and c["npu-driver"]["repo"] == "kernel"
    assert c["xrt"]["state"] == "missing" and c["xrt"]["online"] is False          # Fedora 46 / EPEL 10.4 on
    u = c["unified-memory"]
    assert u["preset"] == "ai" and u["target_gb"] == 112 and u["state"] == "update"  # 125 GB - 13 GB
    assert set(plan["todo"]) >= {"rocm", "xrt", "unified-memory", "vulkan", "gpu-access"}
    assert "xrt" in plan["online_only"] and not plan["offline_ready"]
    # The model servers are containers with their own Mesa/ROCm: the amdgpu driver, its render node and /dev/kfd
    # make Vulkan and ROCm possible for them now; the host's own Vulkan/ROCm packages are reported apart.
    rt = plan["runtime"]
    assert rt["possible"] == {"vulkan": True, "rocm": True, "cuda": False, "npu": False}
    assert rt["engines"][0] == "lemonade" and rt["backends"] == ["vulkan", "rocm", "cpu"]
    assert rt["after_install"]["npu"] and not rt["npu_drivers"]  # XRT still to come
    assert rt["host"] == {"vulkan": False, "rocm": False, "lemonade": False} and rt["memory_limit_gb"] == 62.5
    icd = tmp_path / "usr/share/vulkan/icd.d/radeon_icd.x86_64.json"
    icd.parent.mkdir(parents=True)
    icd.write_text("{}")
    assert ad.make_plan(ctx)["runtime"]["host"]["vulkan"] is True


def test_strix_halo_ready_when_everything_is_in(tmp_path):
    installed = {**FEDORA_ROCM, "xrt": "2.25.0-2.fc45", "mesa-vulkan-drivers": "26.0", "vulkan-loader": "1.4",
                 "vulkan-tools": "1.4", "amd-gpu-firmware": "20261019"}
    extra = {"usr/share/vulkan/icd.d/radeon_icd.x86_64.json": "{}", "opt/rocm-none": "",
             ad.TTM_CONF.lstrip("/"): ad.ttm_conf(112), ad.NPU_LIMITS.lstrip("/"): "x\n"}
    ctx = machine(tmp_path, "strix", "fedora", installed=installed, extra=extra)
    (tmp_path / "etc/group").write_text((tmp_path / "etc/group").read_text()
                                        .replace("render:x:105:", "render:x:105:admin").replace("video:x:39:", "video:x:39:admin"))
    ctx.runner.missing.discard("xrt-smi")
    plan = ad.make_plan(ctx)
    assert plan["todo"] == [] and plan["blocked"] == [], plan
    rt = plan["runtime"]
    assert rt["npu_drivers"] and rt["host"]["rocm"] and "vllm" in rt["engines"]
    assert rt["possible"]["npu"] is False and rt["npu_endpoint"] is None     # no host Lemonade serving the NPU yet
    ctx.runner.on("systemctl", "is-active", ad.NPU_UNIT, stdout="active\n")
    assert ad.make_plan(ctx)["runtime"]["possible"]["npu"] is False          # lemond answers, but no lemonade-server
    served = machine(tmp_path / "npu", "strix", "fedora", installed={**installed, "lemonade-server": "11.5-1.fc45"},
                     extra=extra)
    served.runner.on("systemctl", "is-active", ad.NPU_UNIT, stdout="active\n")
    served.runner.missing.discard("xrt-smi")
    rt = ad.make_plan(served)["runtime"]
    assert rt["possible"]["npu"] and rt["npu_endpoint"] == "http://host.docker.internal:13305/api/v1"
    assert rt["npu_key_secret"] is None                                      # a secret's name, never the key


def test_strix_halo_on_almalinux_10_3(tmp_path):
    ctx = machine(tmp_path, "strix", "el", secure_boot=True)
    facts = ad.scan(ctx)
    assert facts["base"] == "el" and facts["release"] == "10.3" and facts["secure_boot"]
    assert facts["amd"]["kernel_ok"] is None                       # AMD lists no EL kernel for Ryzen APUs
    assert not facts["npu"]["module"]                              # no amdxdna in 6.12.0-264
    c = components(ad.make_plan(ctx, facts))
    assert c["rocm"]["repo"] == "epel" and c["rocm"]["packages"][0] == "rocm-hip"
    assert c["npu-driver"]["state"] == "missing" and c["npu-driver"]["support"] == "community"
    assert c["npu-driver"]["online"] is False and "dkms" in c["npu-driver"]["packages"]
    assert any("EL 10.4" in n for n in c["npu-driver"]["notes"]) and any("Secure Boot" in n for n in
                                                                          c["npu-driver"]["notes"])
    assert any("best effort" in n for n in c["amdgpu"]["notes"])
    plan = ad.make_plan(ctx, facts, {"rocm_source": "amd"})
    assert components(plan)["rocm"]["packages"] == ["amdrocm10.2", "amdrocm10.2-gfx1151"]
    assert components(plan)["rocm"]["repo"] == "amd-rocm"
    # Lemonade is not packaged for EL, but Quorate's Lemonade is a container: possible wherever Vulkan is
    assert plan["runtime"]["engines"][0] == "lemonade" and plan["runtime"]["possible"]["vulkan"]
    assert plan["runtime"]["host"]["lemonade"] is False


def test_el_10_4_has_the_npu_driver_in_its_kernel(tmp_path):
    ctx = machine(tmp_path, "strix", "el")
    (tmp_path / "etc/os-release").write_text((tmp_path / "etc/os-release").read_text().replace("10.3", "10.4"))
    ctx.runner.on("uname", "-r", stdout="6.12.0-290.el10.x86_64\n")
    c = components(ad.make_plan(ctx))
    assert c["npu-driver"]["repo"] == "kernel" and c["npu-driver"]["state"] == "blocked"   # module file not there
    assert c["xrt"]["online"] is True                              # EPEL 10.4


def test_gorgon_halo_495_waits_for_linux_7_4_and_caps_the_gpu(tmp_path):
    ctx = machine(tmp_path, "gorgon", "fedora")
    facts = ad.scan(ctx)
    assert facts["hardware"]["codename"] == "Gorgon Halo" and facts["npu"]["needs_kernel"] == "7.4"
    c = components(ad.make_plan(ctx, facts))
    assert c["npu-driver"]["state"] == "blocked" and any("Linux 7.4" in n for n in c["npu-driver"]["notes"])
    assert c["unified-memory"]["target_gb"] == 160                 # 187 - 19 = 168, capped at 160 (blueprint 1.2)
    assert ad.memory_target_gb("balanced", 187.5, "Gorgon Halo") == 140


def test_amd_iommu_off_blocks_the_npu(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora", extra={"proc/cmdline": "ro amd_iommu=off quiet"})
    c = components(ad.make_plan(ctx))
    assert c["npu-driver"]["state"] == "blocked" and any("amd_iommu=off" in n for n in c["npu-driver"]["notes"])


def test_old_npu_firmware_needs_an_update(tmp_path):
    ctx = machine(tmp_path, "strix", "fedora")
    (tmp_path / "sys/bus/pci/drivers/amdxdna/0000:c6:00.1/fw_version").write_text("1.0.0.166\n")
    c = components(ad.make_plan(ctx))
    assert c["npu-firmware"]["state"] == "update" and "amd-gpu-firmware" in c["npu-firmware"]["packages"]


def test_gb10_on_dgx_os_is_ready(tmp_path):
    ctx = machine(tmp_path, "gb10", "ubuntu-layer", "consumer-server", installed={"nvidia-container-toolkit": "1.18.0-1"})
    facts = ad.scan(ctx)
    assert facts["hardware"]["profile"] == "nvidia-gb10" and facts["arch"] == "aarch64"
    nv = facts["nvidia"]
    assert nv["loaded"] and nv["version"] == "580.95.05" and nv["open"] and nv["toolkit"] and nv["docker_runtime"]
    plan = ad.make_plan(ctx, facts)
    c = components(plan)
    assert c["nvidia-driver"]["state"] == "ready" and c["nvidia-driver"]["packages"] == []
    assert c["nvidia-container-toolkit"]["state"] == "ready" and plan["todo"] == []
    assert plan["runtime"]["engines"][0] == "vllm" and plan["runtime"]["backend"] == "cuda"


def test_gb10_on_the_experimental_installer_leaves_the_driver_to_s6(tmp_path):
    ctx = machine(tmp_path, "gb10", "fedora")
    c = components(ad.make_plan(ctx))
    assert c["nvidia-driver"]["state"] == "manual" and any("S6" in n for n in c["nvidia-driver"]["notes"])
    assert c["nvidia-container-toolkit"]["state"] == "missing" and c["nvidia-container-toolkit"]["repo"] == "nvidia-ctk"


@pytest.mark.parametrize("base,repo,first", [("fedora", "rpmfusion", "akmod-nvidia"),
                                             ("el", "almalinux-nvidia", "nvidia-open-kmod")])
def test_an_nvidia_desktop(tmp_path, base, repo, first):
    ctx = machine(tmp_path, "rtx", base)
    facts = ad.scan(ctx)
    assert facts["hardware"]["profile"] == "nvidia" and facts["nvidia"]["nouveau"] and not facts["nvidia"]["loaded"]
    plan = ad.make_plan(ctx, facts)
    c = components(plan)
    assert c["nvidia-driver"]["repo"] == repo and c["nvidia-driver"]["packages"][0] == first
    assert any("nouveau" in n for n in c["nvidia-driver"]["notes"])
    assert plan["todo"] == ["nvidia-driver", "nvidia-container-toolkit"] and plan["restart_after"]
    assert "amdgpu" not in c and "unified-memory" not in c


def test_nvidia_from_the_cuda_repository_on_el(tmp_path):
    ctx = machine(tmp_path, "rtx", "el")
    c = components(ad.make_plan(ctx, None, {"nvidia_source": "cuda"}))
    assert c["nvidia-driver"]["repo"] == "cuda" and "nvidia-open" in c["nvidia-driver"]["packages"]


def test_cpu_only_needs_nothing(tmp_path):
    ctx = machine(tmp_path, "cpu", "fedora")
    plan = ad.make_plan(ctx)
    assert plan["components"] == [] and plan["todo"] == [] and plan["runtime"]["backend"] == "cpu"
    assert [f["key"] for f in ad.AiDrivers().schema(ctx)["fields"]] == ["found", "cpu"]


def test_memory_presets():
    assert ad.memory_target_gb("kernel", 128) is None
    assert ad.memory_target_gb("ai", 128) == 115 and ad.memory_target_gb("balanced", 128) == 96
    assert ad.memory_target_gb("ai", 64) == 56 and ad.memory_target_gb("ai", 16) == 8
    text = ad.ttm_conf(115)
    assert "options ttm pages_limit=30146560 page_pool_size=30146560" in text


def test_schema_per_edition(tmp_path):
    ctx = machine(tmp_path, "strix", "el", "dod-server")
    keys = {f["key"]: f for f in ad.AiDrivers().schema(ctx)["fields"]}
    assert keys["source"]["default"] == "offline" and keys["allow_online"]["default"] is False
    assert "rocm_source" in keys and "allow_unsigned_packs" in keys and keys["unified_memory"]["default"] == "ai"
    ctx2 = machine(tmp_path / "d", "strix", "fedora", "consumer-desktop")
    keys2 = {f["key"]: f for f in ad.AiDrivers().schema(ctx2)["fields"]}
    assert keys2["source"]["default"] == "auto" and "allow_online" not in keys2
    assert keys2["unified_memory"]["default"] == "balanced"


def test_catalog_for_driver_packs():
    cat = ad.catalog_for("el", "amd-halo")
    assert set(cat) == {"amdgpu", "vulkan", "rocm", "npu-firmware", "npu-driver", "xrt"}
    assert cat["rocm"]["repo"] == "epel"
    assert ad.catalog_for("el", "amd-halo", "el-amd")["rocm"]["packages"][0] == "amdrocm10.2"
    assert ad.catalog_for("fedora", "nvidia")["nvidia-driver"]["repo"] == "rpmfusion"
    assert ad.catalog_for("fedora", "cpu") == {}


def test_the_page_fixtures_come_from_these_modules():
    """tests/ui/fixtures/ai-hardware-*.json are what the modules say (python3 tests/ui/ai_hardware_fixtures.py)."""
    import subprocess
    import sys
    from coretools import ROOT
    r = subprocess.run([sys.executable, str(ROOT / "tests/ui/ai_hardware_fixtures.py"), "--check"], capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stdout + r.stderr
