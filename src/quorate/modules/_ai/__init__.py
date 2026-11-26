"""Helpers of the `ai` and `ai-models` setup modules (S3). The engine skips files and folders that start with "_",
so nothing here is a setup module of its own.

  runtimes   which model servers this machine gets (hardware profile -> Lemonade, llama.cpp, vLLM) and the memory
             budget for models
  catalogue  the curated models (Hugging Face repositories with pinned revisions, sizes and SHA-256) and the
             starter set per machine
  quant      GGUF file names: quantisation, split files, and the file that fits this machine
  hf         Hugging Face: links, the file list API, resumable downloads with the LFS SHA-256 checked
  pack       Quorate AI packs (quorate-ai-pack.json): checking, checksums, ECDSA/RSA signatures with openssl
  store      the model registry, agents, API keys (hashes only), jobs, the provenance log and the router config
  router     the one OpenAI-compatible endpoint (runs in its own container; standard library only)
  mcp        small MCP servers (Streamable HTTP) the agents use: read-only files, web search (container)
"""
