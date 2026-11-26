"""Which model servers ("runtimes") this machine gets, chosen from the hardware profile (blueprint 3.6), the person's
choices and, when S7's ai-drivers module is there, what its drivers are ready for. docs/decisions/ai.md has the
matrix and the sources.

  amd-halo / amd   Lemonade Server (llama.cpp, Vulkan by default or ROCm) for GGUF; vLLM on ROCm (gfx1151 image
                   from AMD) for safetensors when chosen; the XDNA 2 NPU through a Lemonade on the host (FastFlowLM)
                   when the drivers are ready
  nvidia-gb10      vLLM in NVIDIA's container (NGC, arm64) for safetensors + llama.cpp CUDA 13 for GGUF
  nvidia           llama.cpp CUDA 13 for GGUF; vLLM (upstream image) for safetensors on GPUs with 16 GB or more
  cpu              llama.cpp on the processor

Every runtime is a container in its own stack (src/stacks/ai-*) on the shared Docker network "quorate", with no host
port: only the router (stack "ai", 127.0.0.1:8000, https://ai.<domain>) talks to them, with a key of their own.
"""

from __future__ import annotations

from typing import Any

ROUTER_PORT = 8000
CHAT_PORT = 8001

RUNTIMES: dict[str, dict] = {
    "lemonade": {
        "title": "Lemonade Server", "engine": "llama.cpp on the Radeon GPU (Vulkan or ROCm)", "stack": "ai-lemonade",
        "container": "ai-lemonade", "port": 13305, "internal": "http://ai-lemonade:13305/api/v1",
        "health": "/live", "formats": ["gguf"], "arch": ["x86_64"], "multi": True,
        "image": "ghcr.io/lemonade-sdk/lemonade-server:v2026.48.3", "image_gb": 0.26},
    "llamacpp": {
        "title": "llama.cpp", "engine": "llama.cpp on the processor", "stack": "ai-llamacpp",
        "container": "ai-llamacpp", "port": 8080, "internal": "http://ai-llamacpp:8080/v1", "health": "/health",
        "formats": ["gguf"], "arch": ["x86_64", "aarch64"], "multi": True,
        "image": "ghcr.io/ggml-org/llama.cpp:server-b12723", "image_gb": 0.3},
    "llamacpp-cuda": {
        "title": "llama.cpp (CUDA)", "engine": "llama.cpp on the NVIDIA GPU (CUDA 13)", "stack": "ai-llamacpp-cuda",
        "container": "ai-llamacpp-cuda", "port": 8080, "internal": "http://ai-llamacpp-cuda:8080/v1",
        "health": "/health", "formats": ["gguf"], "arch": ["x86_64", "aarch64"], "multi": True,
        "image": "ghcr.io/ggml-org/llama.cpp:server-cuda13-b12723", "image_gb": 2.75},
    "vllm": {
        "title": "vLLM", "engine": "vLLM on the NVIDIA GPU (CUDA)", "stack": "ai-vllm", "container": "ai-vllm",
        "port": 8000, "internal": "http://ai-vllm:8000/v1", "health": "/health", "formats": ["safetensors"],
        "arch": ["x86_64", "aarch64"], "multi": False,
        "images": {"ngc": "nvcr.io/nvidia/vllm:26.11-py3", "upstream": "vllm/vllm-openai:v0.34.0"},
        "image_gb": 11.6},
    "vllm-rocm": {
        "title": "vLLM (ROCm)", "engine": "vLLM on the Radeon GPU (ROCm 10.2)", "stack": "ai-vllm-rocm",
        "container": "ai-vllm-rocm", "port": 8000, "internal": "http://ai-vllm-rocm:8000/v1", "health": "/health",
        "formats": ["safetensors"], "arch": ["x86_64"], "multi": False,
        "image": "rocm/vllm:rocm10.2.0_ubuntu24.04_py3.14-pytorch_2.14.0_vllm-0.32.0", "image_gb": 23.0},
    "npu": {
        "title": "Lemonade on the NPU", "engine": "FastFlowLM on the XDNA 2 NPU (Lemonade on the host)", "stack": None,
        "container": None, "port": 13305, "internal": "http://host.docker.internal:13305/api/v1", "health": "/live",
        "formats": ["flm"], "arch": ["x86_64"], "multi": True, "image": None, "image_gb": 0},
}
STACKS = sorted({r["stack"] for r in RUNTIMES.values() if r["stack"]})
# gfx targets AMD's vLLM images support (ROCm AI ecosystem docs, vLLM page, Nov 2026)
VLLM_ROCM_GFX = {"gfx1151", "gfx1150", "gfx1152", "gfx1100", "gfx1101", "gfx1102", "gfx1200", "gfx1201", "gfx942",
                 "gfx950"}
LEMONADE_BACKENDS = ("vulkan", "rocm")


def drivers_status(ctx: Any) -> dict:
    """What S7's ai-drivers module says the drivers make possible, normalised ({} when that module is not there or
    failed: then the hardware profile decides). The rule (docs/decisions/integration.md): the drivers report what is
    possible, this module chooses among it."""
    provider = ctx.provider("ai-drivers") if hasattr(ctx, "provider") else None
    if provider is None:
        return {}
    try:
        if hasattr(provider, "runtime"):
            raw = provider.runtime(ctx)
        else:
            raw = (provider.status(ctx) or {}).get("runtime") if hasattr(provider, "status") else provider
        return normalize_drivers(raw) if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001 - another area's provider must not break the AI setup
        return {}


def normalize_drivers(raw: dict) -> dict:
    """S7's runtime report (ai_drivers.possible_runtime: {"scanned", "possible": {vulkan, rocm, cuda, npu},
    "after_install", "nvidia": {driver, toolkit}, "npu_drivers", "npu_endpoint", "npu_key_secret",
    "memory_limit_gb"}) as the facts the choice needs: {"scanned", "gpu": {"ready", "rocm", "detail"},
    "nvidia": {"driver", "container_toolkit"}, "npu": {"ready", "drivers_ready", "endpoint", "key_secret"},
    "unified_memory": {"gpu_visible_gb"}, "pending": [...]}. A report already in that shape is kept."""
    if "possible" not in raw or not isinstance(raw.get("possible"), dict):
        return raw
    poss, after = raw["possible"], raw.get("after_install") or {}
    out: dict = {"scanned": bool(raw.get("scanned", True)),
                 "pending": sorted(k for k, v in after.items() if v and not poss.get(k))}
    out["gpu"] = {"ready": bool(poss.get("vulkan")), "rocm": bool(poss.get("rocm")),
                  "detail": "" if poss.get("vulkan") else
                  "The Radeon GPU's driver (amdgpu) is not loaded or has no render node: the models run on the "
                  "processor until it has."}
    nv = raw.get("nvidia") or {}
    out["nvidia"] = {"driver": bool(nv.get("driver")), "container_toolkit": bool(nv.get("toolkit"))}
    endpoint = raw.get("npu_endpoint")
    out["npu"] = {"ready": bool(poss.get("npu") and endpoint), "drivers_ready": bool(raw.get("npu_drivers")),
                  "endpoint": endpoint, "key_secret": raw.get("npu_key_secret")}
    if raw.get("memory_limit_gb"):
        out["unified_memory"] = {"gpu_visible_gb": raw["memory_limit_gb"]}
    return out


def budget_gb(hw: dict, reserve_gb: float | None = None, drivers: dict | None = None) -> float:
    """Memory the models may use together, in GB.

    Unified memory (Halo, GB10): all of it but a reserve for the system and the apps (15 %, at least 8 GB), and no
    more than the GPU may map (S7 reports it after setting the GTT/TTM limits). A discrete GPU: 92 % of its own
    memory. The processor alone: half the memory."""
    mem = float(hw.get("memory_gb") or 0)
    drivers = drivers or {}
    if hw.get("unified_memory"):
        reserve = float(reserve_gb) if reserve_gb is not None else max(8.0, round(mem * 0.15))
        out = mem - reserve
        visible = (drivers.get("unified_memory") or {}).get("gpu_visible_gb")
        if visible:
            out = min(out, float(visible))
        return round(max(out, 0.0), 1)
    gpu = hw.get("gpu_memory_gb")
    if gpu and hw.get("profile") in ("nvidia", "amd"):
        return round(float(gpu) * 0.92, 1)
    return round(mem * 0.5, 1)


def _nvidia_ready(hw: dict, drivers: dict) -> tuple[bool, str]:
    """When the drivers module scanned, its answer wins; otherwise the hardware profile decides."""
    nv = drivers.get("nvidia")
    gb10 = hw.get("profile") == "nvidia-gb10"
    if nv is not None:
        if not nv.get("driver"):
            return False, "The NVIDIA driver is not loaded yet: the models run on the processor until it is."
        if not nv.get("container_toolkit"):
            return False, (f"Docker cannot use the {'GB10' if gb10 else 'NVIDIA'} GPU yet (NVIDIA Container "
                           "Toolkit): the models run on the processor until it can.")
        return True, ""
    if gb10:
        return True, ""
    if not hw.get("nvidia_driver"):
        return False, "The NVIDIA driver is not installed yet: the models run on the processor until it is."
    return True, ""


def _amd_ready(hw: dict, drivers: dict) -> tuple[bool, str]:
    """When the drivers module scanned, its answer wins; otherwise the hardware profile decides."""
    gpu = drivers.get("gpu")
    if gpu is not None:
        if not gpu.get("ready"):
            return False, gpu.get("detail") or "The Radeon GPU's driver is not ready yet."
        return True, ""
    if not hw.get("dri"):
        return False, "The Radeon GPU has no driver (no /dev/dri): the models run on the processor until it has."
    return True, ""


def _rocm_possible(hw: dict, drivers: dict) -> bool:
    gpu = drivers.get("gpu")
    if gpu is not None and "rocm" in gpu:
        return bool(gpu["rocm"])
    return bool(hw.get("kfd", True))


def plan(hw: dict, *, edition: str, arch: str, choices: dict | None = None, drivers: dict | None = None,
         has_safetensors: bool = False) -> dict:
    """The runtimes for this machine.

    {"profile", "gguf": runtime id, "safetensors": runtime id | None, "npu": bool, "budget_gb", "backend",
     "vllm_image": "ngc" | "upstream" | None, "runtimes": [{id, title, engine, why, on}], "notes": [...]}"""
    choices = dict(choices or {})
    drivers = dict(drivers or {})
    profile = hw.get("profile") or "cpu"
    dod = edition.startswith("dod")
    vllm_choice = choices.get("vllm", "auto")          # auto | on | off
    notes: list[str] = []
    out: dict = {"profile": profile, "gguf": "llamacpp", "safetensors": None, "npu": False, "backend": None,
                 "vllm_image": None, "budget_gb": budget_gb(hw, choices.get("reserve_gb") or None, drivers)}
    why: dict[str, str] = {"llamacpp": "Runs GGUF models on the processor."}

    if profile in ("amd-halo", "amd") and arch == "x86_64":
        ready, problem = _amd_ready(hw, drivers)
        if ready:
            backend = choices.get("backend") or "vulkan"
            if backend not in LEMONADE_BACKENDS:
                backend = "vulkan"
            rocm = _rocm_possible(hw, drivers)
            if backend == "rocm" and not rocm:
                backend = "vulkan"
                notes.append("ROCm is not possible here yet (no /dev/kfd, or the kernel is too old for this GPU): "
                             "Lemonade uses Vulkan until it is.")
            out.update(gguf="lemonade", backend=backend)
            why["lemonade"] = (f"AMD's model server: GGUF models on the {hw.get('gfx') or 'Radeon'} GPU with "
                               f"llama.cpp {'Vulkan (RADV)' if backend == 'vulkan' else 'ROCm'}.")
            gfx = hw.get("gfx")
            want = vllm_choice == "on" or (vllm_choice == "auto" and has_safetensors)
            if want and not rocm:
                notes.append("vLLM on Radeon needs ROCm, which is not possible here yet: GGUF models only.")
            elif want and gfx in VLLM_ROCM_GFX:
                out["safetensors"] = "vllm-rocm"
                why["vllm-rocm"] = (f"Runs Hugging Face (safetensors) models as they are, with AMD's ROCm 10.2 "
                                    f"vLLM image for {gfx} (about 23 GB to download).")
                if dod:
                    notes.append("vLLM on ROCm: AMD lists Ubuntu only for Ryzen APUs; on Enterprise Linux it is "
                                 "best effort (the container brings ROCm, the host kernel's amdgpu driver does the rest).")
            elif want:
                notes.append(f"vLLM on ROCm has no image for {gfx or 'this GPU'}: GGUF models only.")
            npu = drivers.get("npu") or {}
            if hw.get("npu") and choices.get("npu", True) is not False:
                if npu.get("ready"):
                    out["npu"] = True
                    why["npu"] = "Small models on the XDNA 2 NPU, next to the GPU (Lemonade with FastFlowLM)."
                elif npu.get("drivers_ready"):
                    notes.append("The NPU's driver, firmware and XRT are ready; its model server (Lemonade with "
                                 "FastFlowLM on the host) is not set up yet.")
                else:
                    notes.append("The NPU is there, but its driver, firmware and runtime are not ready yet "
                                 "(amdxdna, NPU firmware 1.1+, FastFlowLM): the GPU does all the work for now.")
        else:
            notes.append(problem)
    elif profile in ("nvidia-gb10", "nvidia"):
        ready, problem = _nvidia_ready(hw, drivers)
        if ready:
            out["gguf"] = "llamacpp-cuda"
            why["llamacpp-cuda"] = "GGUF models on the NVIDIA GPU (llama.cpp, CUDA 13)."
            gb10 = profile == "nvidia-gb10"
            big_enough = gb10 or float(hw.get("gpu_memory_gb") or 0) >= 16
            want = vllm_choice == "on" or (vllm_choice == "auto" and (gb10 or has_safetensors))
            if want and big_enough:
                out["safetensors"] = "vllm"
                out["vllm_image"] = "ngc" if gb10 else "upstream"
                why["vllm"] = ("Hugging Face models as they are, in NVIDIA's vLLM container for the GB10 (NGC 26.11)."
                               if gb10 else "Hugging Face models as they are, with vLLM 0.34 (CUDA).")
            elif want:
                notes.append("vLLM needs a GPU with 16 GB or more: GGUF models only on this one.")
        else:
            notes.append(problem)
    elif profile in ("amd-halo", "amd"):
        notes.append("AMD GPUs are served on x86_64 only: the models run on the processor.")
    if out["gguf"] == "llamacpp" and profile != "cpu" and set(drivers.get("pending") or ()) & {"vulkan", "cuda"}:
        notes.append("Once the AI drivers are in (AI hardware page, and a restart where it says so), the next Apply "
                     "moves the models to the GPU.")

    out["runtimes"] = []
    chosen = [out["gguf"]] + ([out["safetensors"]] if out["safetensors"] else []) + (["npu"] if out["npu"] else [])
    for rid in chosen:
        meta = RUNTIMES[rid]
        out["runtimes"].append({"id": rid, "title": meta["title"], "engine": meta["engine"], "why": why.get(rid, ""),
                                "stack": meta["stack"], "port": meta["port"], "on": True,
                                "image": image_of(rid, out), "formats": meta["formats"]})
    out["notes"] = notes
    return out


def image_of(runtime_id: str, plan_: dict | None = None) -> str | None:
    meta = RUNTIMES[runtime_id]
    if "images" in meta:
        return meta["images"].get((plan_ or {}).get("vllm_image") or "upstream")
    return meta.get("image")


def runtime_for(fmt: str, plan_: dict, prefer: list[str] | None = None) -> str | None:
    """The runtime of this machine that serves a model of this format (a pack's preference wins when it is here)."""
    here = [r["id"] for r in plan_.get("runtimes", [])]
    for rid in prefer or []:
        if rid in here and fmt in RUNTIMES.get(rid, {}).get("formats", []):
            return rid
    if fmt == "gguf":
        return plan_.get("gguf")
    if fmt == "safetensors":
        return plan_.get("safetensors")
    if fmt == "flm":
        return "npu" if plan_.get("npu") else None
    return None
