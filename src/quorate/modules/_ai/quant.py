"""GGUF quantisations and the file of a Hugging Face repository that fits this machine.

A GGUF repository usually holds one model in several quantisations ("Q4_K_M", "Q8_0", "MXFP4" ...), sometimes split
into parts ("...-00001-of-00003.gguf", often in a sub-folder per quantisation), plus helper files that are not the
model ("mmproj-*" vision projectors, "mtp-"/"dflash-"/"eagle3-" draft models). pick() chooses:

  1. the quantisation the link named ("org/repo:Q8_0"), if the repository has it;
  2. otherwise the first of PREFERENCE that fits the memory budget: MXFP4 (the format gpt-oss was trained in), then
     Q4_K_M (the usual balance of size and quality), then better ones while they fit, then smaller ones;
  3. nothing when even the smallest does not fit (the answer says how much it needs).

A safetensors repository (for vLLM) is all its *.safetensors shards plus the config and tokenizer files, never the
"original/" or "metal/" copies some repositories add.
"""

from __future__ import annotations

import re

from quorate.modules._ai.catalogue import need_gb

PREFERENCE = ["MXFP4", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "Q4_K_S", "IQ4_XS", "IQ4_NL", "Q4_0", "Q4_1", "Q3_K_L",
              "Q3_K_M", "IQ3_M", "Q3_K_S", "IQ3_XS", "IQ3_XXS", "Q2_K_L", "Q2_K", "IQ2_M", "IQ2_S", "IQ2_XS", "IQ2_XXS",
              "IQ1_M", "IQ1_S", "BF16", "F16", "F32"]
# A larger quantisation is only worth it when the model is small next to the budget.
QUALITY_STEP_UP = {"Q5_K_M": 0.45, "Q6_K": 0.35, "Q8_0": 0.25}
QUANT = re.compile(r"(?:^|[-_.])((?:UD-)?(?:I?Q\d(?:_[A-Z0-9]+)*|MXFP4(?:_MOE)?|BF16|F16|F32|FP16))(?=[-_.]|$)",
                   re.I)
SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)
HELPER = re.compile(r"(^|/)(mmproj|mtp|dflash|eagle3?|draft)[-_.]", re.I)
SAFETENSORS_EXTRA = re.compile(r"^(config\.json|generation_config\.json|tokenizer(\.json|_config\.json|\.model)?|"
                               r"special_tokens_map\.json|chat_template\.(jinja|json)|preprocessor_config\.json|"
                               r"processor_config\.json|vocab\.(json|txt)|merges\.txt|model\.safetensors\.index\.json|"
                               r"added_tokens\.json|tiktoken\.model|.*\.tiktoken|LICENSE|USAGE_POLICY)$", re.I)
SKIP_DIRS = ("original/", "metal/", "onnx/", "openvino/", ".git")


def quant_of(path: str) -> str | None:
    """'Qwen3.6-35B-A3B-Q4_K_M.gguf' -> 'Q4_K_M'; 'Q8_0/model-00001-of-00002.gguf' -> 'Q8_0'."""
    name = SPLIT.sub(".gguf", path)
    for part in reversed(re.split(r"/", name)):
        stem = re.sub(r"\.gguf$", "", part, flags=re.I)
        found = QUANT.findall(stem)
        if found:
            q = found[-1].upper().replace("UD-", "")
            return "F16" if q == "FP16" else q.replace("MXFP4_MOE", "MXFP4")
    return None


def is_helper(path: str) -> bool:
    return bool(HELPER.search(path))


def gguf_groups(files: list[dict]) -> dict[str, list[dict]]:
    """{quantisation: [files of that model, parts in order]} for the model files of a GGUF repository."""
    groups: dict[str, list[dict]] = {}
    for f in files:
        path = f.get("path", "")
        if not path.lower().endswith(".gguf") or is_helper(path) or path.startswith(SKIP_DIRS):
            continue
        q = quant_of(path) or "unknown"
        groups.setdefault(q, []).append(f)
    for q in groups:
        groups[q].sort(key=lambda f: f["path"])
    return groups


def mmproj_for(files: list[dict]) -> dict | None:
    """The vision projector to go with a model: Q8_0 if there is one, else the smallest."""
    proj = [f for f in files if re.search(r"(^|/)mmproj[-_.].*\.gguf$", f.get("path", ""), re.I)]
    if not proj:
        return None
    q8 = [f for f in proj if quant_of(f["path"]) == "Q8_0"]
    return (q8 or sorted(proj, key=lambda f: f.get("size") or 0))[0]


def _rank(q: str) -> int:
    return PREFERENCE.index(q) if q in PREFERENCE else len(PREFERENCE)


def pick_gguf(files: list[dict], budget_gb: float, want: str | None = None, kind: str = "chat") -> dict:
    """{"ok", "quant", "files", "size", "need_gb", "fits", "options": [{quant, size, need_gb, fits}], "why"}."""
    groups = gguf_groups(files)
    options = []
    for q, fs in groups.items():
        size = sum(int(f.get("size") or 0) for f in fs)
        need = need_gb(size, kind)
        options.append({"quant": q, "size": size, "need_gb": need, "fits": need <= budget_gb, "parts": len(fs)})
    options.sort(key=lambda o: (_rank(o["quant"]), o["size"]))
    if not options:
        return {"ok": False, "why": "There is no GGUF model file in this repository.", "options": []}
    by_q = {o["quant"]: o for o in options}
    chosen = None
    why = ""
    if want:
        w = want.upper()
        if w not in by_q:
            return {"ok": False, "options": options,
                    "why": f"This repository has no {want} file (it has {', '.join(o['quant'] for o in options)})."}
        chosen = by_q[w]
        why = f"{w}, as the link asked."
    else:
        fitting = [o for o in options if o["fits"]]
        if not fitting:
            small = min(options, key=lambda o: o["need_gb"])
            return {"ok": False, "options": options, "need_gb": small["need_gb"],
                    "why": f"Even the smallest file ({small['quant']}) needs about {small['need_gb']} GB; this machine "
                           f"has {budget_gb} GB for models."}
        chosen = fitting[0]
        why = f"{chosen['quant']}: the best balance of quality and speed that fits."
        if chosen["quant"] == "Q4_K_M":
            for better in ("Q8_0", "Q6_K", "Q5_K_M"):
                o = by_q.get(better)
                if o and o["fits"] and o["need_gb"] <= budget_gb * QUALITY_STEP_UP[better]:
                    chosen, why = o, f"{better}: higher quality, and it is small next to this machine's memory."
                    break
    return {"ok": True, "quant": chosen["quant"], "files": groups[chosen["quant"]], "size": chosen["size"],
            "need_gb": chosen["need_gb"], "fits": chosen["fits"], "options": options, "why": why}


def pick_safetensors(files: list[dict], budget_gb: float, kind: str = "chat") -> dict:
    model = [f for f in files if f.get("path", "").endswith(".safetensors") and not f["path"].startswith(SKIP_DIRS)
             and "/" not in f["path"]]
    if not model:
        return {"ok": False, "why": "There are no safetensors files at the top of this repository."}
    extra = [f for f in files if "/" not in f.get("path", "") and SAFETENSORS_EXTRA.match(f["path"])]
    chosen = sorted(model, key=lambda f: f["path"]) + sorted(extra, key=lambda f: f["path"])
    size = sum(int(f.get("size") or 0) for f in chosen)
    need = need_gb(size, kind)
    ok = need <= budget_gb
    return {"ok": ok, "quant": None, "files": chosen, "size": size, "need_gb": need, "fits": ok,
            "why": "All of the model's safetensors files, for vLLM." if ok else
                   f"It needs about {need} GB; this machine has {budget_gb} GB for models."}


def model_name(repo: str, quant: str | None = None) -> str:
    """A short, safe model id: 'ggml-org/Qwen3.6-35B-A3B-GGUF' -> 'qwen3.6-35b-a3b'."""
    base = repo.split("/")[-1]
    base = re.sub(r"[-_.]?gguf$", "", base, flags=re.I)
    name = re.sub(r"[^a-z0-9._-]+", "-", base.lower()).strip("-._") or "model"
    return name[:60]
