"""The curated models Quorate offers and the starter set each kind of machine gets at its first setup.

Every entry is a Hugging Face repository at a pinned revision (commit), with the file's size and SHA-256 as the
Hugging Face API reported them on 26 Nov 2026 (GET /api/models/<repo>/tree/<revision>). A download is refused when
the API reports another hash for the same revision. All of them are Apache-2.0, so they can also go on an AI pack.
Safetensors entries (vLLM) list no files: the planner reads the repository's file list at download time.
"""

from __future__ import annotations

GB = 1000 ** 3

CATALOGUE: list[dict] = [
    {"id": "gpt-oss-120b-gguf", "name": "gpt-oss-120b", "title": "gpt-oss 120B", "kind": "chat", "format": "gguf",
     "repo": "ggml-org/gpt-oss-120b-GGUF", "revision": "f59990363fbbb67f01bce03e5e7bf0929e3e320b",
     "file": "gpt-oss-120b-MXFP4.gguf", "size": 63387346208,
     "sha256": "582bd40f6886200101f4c4ed9f25f3fe80cc14c86e9e2b37746cd8904a0c622d", "quant": "MXFP4",
     "license": "apache-2.0", "ctx": 32768,
     "about": "OpenAI's open-weight reasoning model (117B, mixture of experts). The best answers on a 128 GB machine."},
    {"id": "gpt-oss-120b", "name": "gpt-oss-120b", "title": "gpt-oss 120B (vLLM)", "kind": "chat",
     "format": "safetensors", "repo": "openai/gpt-oss-120b", "revision": "b5c939de8f754692c1647ca79fbf85e8c1e70f8a",
     "size": 65276859410, "quant": "MXFP4", "license": "apache-2.0", "ctx": 32768,
     "about": "The same model as Hugging Face publishes it, for vLLM (NVIDIA GB10, or vLLM on ROCm)."},
    {"id": "gpt-oss-20b-gguf", "name": "gpt-oss-20b", "title": "gpt-oss 20B", "kind": "chat", "format": "gguf",
     "repo": "ggml-org/gpt-oss-20b-GGUF", "revision": "41e8a94d15d62070b36cf4553a0250717ecf46b8",
     "file": "gpt-oss-20b-MXFP4.gguf", "size": 12109566624,
     "sha256": "27cd6c432c7672cb812a92f611cf3ba7bbc35928262bb1e1253ff4ee6ae35901", "quant": "MXFP4",
     "license": "apache-2.0", "ctx": 32768,
     "about": "A fast reasoning model that fits in 16 GB."},
    {"id": "gpt-oss-20b", "name": "gpt-oss-20b", "title": "gpt-oss 20B (vLLM)", "kind": "chat",
     "format": "safetensors", "repo": "openai/gpt-oss-20b", "revision": "6cee5e81ee83917806bbde320786a8fb61efebee",
     "size": 13761316904, "quant": "MXFP4", "license": "apache-2.0", "ctx": 32768,
     "about": "gpt-oss 20B for vLLM on an NVIDIA GPU with 16 GB or more."},
    {"id": "qwen3.6-35b-a3b", "name": "qwen3.6-35b-a3b", "title": "Qwen3.6 35B-A3B", "kind": "chat",
     "format": "gguf", "repo": "ggml-org/Qwen3.6-35B-A3B-GGUF", "revision": "52f9f9b8052fb9c8b69bba4a95eda0f319ac3d2a",
     "file": "Qwen3.6-35B-A3B-Q4_K_M.gguf", "size": 20542732576,
     "sha256": "f4ffe03c9139e6a905a5d346f77d9fabdd179367c3280dfd005d1e75ca5ed8c8", "quant": "Q4_K_M",
     "license": "apache-2.0", "ctx": 32768,
     "about": "Quick everyday model (3B active parameters): drafts, summaries, tool use."},
    {"id": "qwen3.8-27b", "name": "qwen3.8-27b", "title": "Qwen3.8 27B", "kind": "chat", "format": "gguf",
     "repo": "ggml-org/Qwen3.8-27B-GGUF", "revision": "c1869413dece09109e55b7dcc2c77ef382b0d0bd",
     "file": "Qwen3.8-27B-Q4_K_M.gguf", "size": 19403684480,
     "sha256": "d15d4b6de55f662ac40e867702d31afe738d032fa06b829b2b1a21a49d4a48ee", "quant": "Q4_K_M",
     "license": "apache-2.0", "ctx": 32768,
     "about": "A dense 27B model: careful writing and analysis, slower than the mixture-of-experts ones."},
    {"id": "qwen3.5-4b", "name": "qwen3.5-4b", "title": "Qwen3.5 4B", "kind": "chat", "format": "gguf",
     "repo": "ggml-org/Qwen3.5-4B-GGUF", "revision": "8d43d974efc48399cb58957ad49c8b26bf5a109c",
     "file": "Qwen3.5-4B-Q4_K_M.gguf", "size": 3032091584,
     "sha256": "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14", "quant": "Q4_K_M",
     "license": "apache-2.0", "ctx": 16384,
     "about": "Small and quick: runs on the processor alone."},
    {"id": "qwen3-embedding-0.6b", "name": "qwen3-embedding-0.6b", "title": "Qwen3 Embedding 0.6B",
     "kind": "embedding", "format": "gguf", "repo": "Qwen/Qwen3-Embedding-0.6B-GGUF",
     "revision": "370f27d7550e0def9b39c1f16d3fbaa13aa67728", "file": "Qwen3-Embedding-0.6B-Q8_0.gguf",
     "size": 639150592, "sha256": "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439",
     "quant": "Q8_0", "license": "apache-2.0", "ctx": 8192,
     "about": "Turns documents into search vectors, for the agents' knowledge and Open WebUI's document search."},
]

BY_ID = {e["id"]: e for e in CATALOGUE}
EMBEDDING = "qwen3-embedding-0.6b"


def entry(entry_id: str) -> dict | None:
    return BY_ID.get(entry_id)


def starter(profile: str, budget_gb: float, plan: dict) -> list[str]:
    """The catalogue ids the first setup brings to this machine (chat models first, the embedding model last).

    The 128 GB machines get gpt-oss 120B plus a quick model; the GB10 serves gpt-oss 120B on vLLM; smaller
    budgets step down. Everything here fits `budget_gb` together."""
    vllm = plan.get("safetensors") is not None
    if profile == "nvidia-gb10" and vllm:
        picks = ["gpt-oss-120b", "qwen3.6-35b-a3b"] if budget_gb >= 95 else ["gpt-oss-20b", "qwen3.5-4b"]
    elif budget_gb >= 90:
        picks = ["gpt-oss-120b-gguf", "qwen3.6-35b-a3b"]
    elif budget_gb >= 40:
        picks = ["qwen3.6-35b-a3b", "gpt-oss-20b-gguf"]
    elif budget_gb >= 15:
        picks = ["gpt-oss-20b-gguf"]
    else:
        picks = ["qwen3.5-4b"]
    return picks + [EMBEDDING]


def need_gb(size_bytes: int, kind: str = "chat") -> float:
    """Memory a model needs when it runs: its weights plus room for the context (KV cache) and buffers."""
    size = size_bytes / GB
    if kind == "embedding":
        return round(size * 1.1 + 0.5, 1)
    return round(size * 1.08 + 2.0, 1)
