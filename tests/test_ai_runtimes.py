"""Which model servers each machine gets, the memory budget and the starter models (S3): python3 -m pytest
tests/test_ai_runtimes.py"""
import pytest

from ai_fixtures import CPU, CPU_BIG, GB10, GORGON, HALO, HALO_64, HALO_NO_DRIVER, RTX, RTX_NO_DRIVER, RTX_SMALL

from quorate.modules._ai import catalogue, runtimes


def plan(hw, edition="consumer-server", arch=None, **kw):
    return runtimes.plan(hw, edition=edition, arch=arch or hw["arch"], **kw)


def ids(p):
    return [r["id"] for r in p["runtimes"]]


def test_halo_gets_lemonade_on_vulkan_and_vllm_rocm_when_chosen():
    p = plan(HALO)
    assert ids(p) == ["lemonade"] and p["backend"] == "vulkan" and p["gguf"] == "lemonade"
    assert p["safetensors"] is None                       # auto: no safetensors model yet
    assert any("NPU" in n for n in p["notes"])            # an NPU without its runtime is explained
    on = plan(HALO, choices={"vllm": "on", "backend": "rocm"})
    assert ids(on) == ["lemonade", "vllm-rocm"] and on["backend"] == "rocm"
    assert runtimes.image_of("vllm-rocm") == "rocm/vllm:rocm10.2.0_ubuntu24.04_py3.14-pytorch_2.14.0_vllm-0.32.0"
    auto = plan(HALO, has_safetensors=True)
    assert auto["safetensors"] == "vllm-rocm"
    assert plan(HALO, choices={"vllm": "off"}, has_safetensors=True)["safetensors"] is None


def test_gorgon_halo_is_the_same_path_with_more_memory():
    p = plan(GORGON)
    assert ids(p) == ["lemonade"] and p["budget_gb"] > plan(HALO)["budget_gb"]


def test_the_npu_joins_when_s7_says_its_drivers_and_server_are_ready():
    drivers = {"npu": {"ready": True, "endpoint": "http://host.docker.internal:13305/api/v1"}}
    p = plan(HALO, drivers=drivers)
    assert "npu" in ids(p) and p["npu"]
    assert not plan(HALO, drivers=drivers, choices={"npu": False})["npu"]


def test_s7s_runtime_report_is_understood():
    """The rule (docs/decisions/integration.md): ai-drivers reports what the drivers make possible; this module
    chooses among it. Without a report (no ai-drivers module) the hardware profile decides."""
    raw = {"scanned": True, "possible": {"vulkan": True, "rocm": False, "cuda": False, "npu": False},
           "after_install": {"vulkan": True, "rocm": True, "cuda": False, "npu": True}, "npu_drivers": False,
           "npu_endpoint": None, "memory_limit_gb": 112.0, "nvidia": None}
    d = runtimes.normalize_drivers(raw)
    assert d["gpu"]["ready"] and not d["gpu"]["rocm"] and not d["npu"]["ready"]
    assert d["unified_memory"]["gpu_visible_gb"] == 112.0 and d["pending"] == ["npu", "rocm"]
    assert runtimes.budget_gb(HALO, drivers=d) == 104.4          # the reserve is smaller than the GTT limit here
    p = plan(HALO, drivers=d, choices={"backend": "rocm", "vllm": "on"})
    assert ids(p) == ["lemonade"] and p["backend"] == "vulkan"   # ROCm chosen, not possible yet: Vulkan
    assert any("ROCm is not possible" in n for n in p["notes"]) and any("vLLM on Radeon needs ROCm" in n
                                                                        for n in p["notes"])
    broken = runtimes.normalize_drivers({**raw, "possible": {"vulkan": False, "rocm": False, "cuda": False,
                                                             "npu": False}})
    p = plan(HALO, drivers=broken)
    assert ids(p) == ["llamacpp"] and "amdgpu" in " ".join(p["notes"])
    assert ids(plan(HALO)) == ["lemonade"]                       # no report: the profile (dri) decides
    nv = runtimes.normalize_drivers({**raw, "possible": {"vulkan": False, "rocm": False, "cuda": False, "npu": False},
                                     "after_install": {"cuda": True}, "nvidia": {"driver": True, "toolkit": False}})
    p = plan(RTX, drivers=nv)
    assert ids(p) == ["llamacpp"] and any("Container Toolkit" in n for n in p["notes"])
    assert any("next Apply moves the models to the GPU" in n for n in p["notes"])


def test_halo_without_its_gpu_driver_falls_back_to_the_processor():
    p = plan(HALO_NO_DRIVER)
    assert ids(p) == ["llamacpp"] and "/dev/dri" in p["notes"][0]


def test_gb10_gets_vllm_from_ngc_and_llamacpp_cuda():
    p = plan(GB10)
    assert ids(p) == ["llamacpp-cuda", "vllm"] and p["vllm_image"] == "ngc"
    assert runtimes.image_of("vllm", p) == "nvcr.io/nvidia/vllm:26.11-py3"
    assert runtimes.image_of("llamacpp-cuda") == "ghcr.io/ggml-org/llama.cpp:server-cuda13-b12723"
    toolkit_missing = plan(GB10, drivers={"nvidia": {"driver": True, "container_toolkit": False}})
    assert ids(toolkit_missing) == ["llamacpp"] and "Container Toolkit" in toolkit_missing["notes"][0]


def test_nvidia_cards():
    big = plan(RTX, has_safetensors=True)
    assert ids(big) == ["llamacpp-cuda", "vllm"] and big["vllm_image"] == "upstream"
    assert runtimes.image_of("vllm", big) == "vllm/vllm-openai:v0.34.0"
    assert ids(plan(RTX)) == ["llamacpp-cuda"]                       # vLLM only once a model needs it
    small = plan(RTX_SMALL, choices={"vllm": "on"})
    assert ids(small) == ["llamacpp-cuda"] and "16 GB" in small["notes"][0]
    nodrv = plan(RTX_NO_DRIVER)
    assert ids(nodrv) == ["llamacpp"] and "NVIDIA driver" in nodrv["notes"][0]


def test_cpu_and_amd_on_arm():
    assert ids(plan(CPU)) == ["llamacpp"]
    arm = plan(dict(HALO, arch="aarch64"), arch="aarch64")
    assert ids(arm) == ["llamacpp"]


def test_dod_notes_say_rocm_is_best_effort_on_el():
    p = plan(HALO, edition="dod-server", choices={"vllm": "on"})
    assert "vllm-rocm" in ids(p) and any("best effort" in n for n in p["notes"])


@pytest.mark.parametrize("hw,expect", [(HALO, 104.4), (GB10, 101.7), (RTX, 22.1), (CPU, 8.0), (HALO_64, 51.0)])
def test_memory_budget(hw, expect):
    assert runtimes.budget_gb(hw) == expect


def test_reserve_and_s7s_gpu_limit_shrink_the_budget():
    assert runtimes.budget_gb(HALO, reserve_gb=20) == 103.4
    assert runtimes.budget_gb(HALO, drivers={"unified_memory": {"gpu_visible_gb": 96}}) == 96.0


@pytest.mark.parametrize("hw", [HALO, GORGON, HALO_64, GB10, RTX, RTX_SMALL, CPU, CPU_BIG])
def test_starter_models_fit_together_and_have_a_runtime(hw):
    p = plan(hw)
    picks = catalogue.starter(hw["profile"], p["budget_gb"], p)
    assert picks[-1] == catalogue.EMBEDDING
    entries = [catalogue.entry(i) for i in picks]
    assert all(entries)
    need = sum(catalogue.need_gb(e["size"], e["kind"]) for e in entries)
    assert need <= p["budget_gb"], (hw["machine"], picks, need)
    for e in entries:
        assert runtimes.runtime_for(e["format"], p), (hw["machine"], e["id"])


def test_starter_sets_of_the_target_machines():
    assert catalogue.starter("amd-halo", plan(HALO)["budget_gb"], plan(HALO))[:2] == ["gpt-oss-120b-gguf",
                                                                                     "qwen3.6-35b-a3b"]
    gb10 = plan(GB10)
    assert catalogue.starter("nvidia-gb10", gb10["budget_gb"], gb10)[0] == "gpt-oss-120b"     # vLLM, safetensors
    assert catalogue.starter("cpu", plan(CPU)["budget_gb"], plan(CPU))[0] == "qwen3.5-4b"


def test_catalogue_entries_are_pinned():
    for e in catalogue.CATALOGUE:
        assert len(e["revision"]) == 40 and e["license"] == "apache-2.0"
        if e["format"] == "gguf":
            assert len(e["sha256"]) == 64 and e["file"].endswith(".gguf") and e["size"] > 0


def test_runtime_preferences_of_a_pack_win_when_present():
    p = plan(RTX, has_safetensors=True)
    assert runtimes.runtime_for("gguf", p, ["lemonade", "llamacpp-cuda"]) == "llamacpp-cuda"
    assert runtimes.runtime_for("safetensors", p) == "vllm"
    assert runtimes.runtime_for("flm", p) is None
