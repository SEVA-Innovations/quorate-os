# AI on the Quorate machine (S3)

Owner: S3, wave 2. Covers `src/quorate/modules/ai.py`, `ai_models.py`, `src/quorate/modules/_ai/` (helpers; the
engine skips `_` names), `src/stacks/ai*/`, `src/cockpit/quorate/pages/ai.{js,css}`, `editions/fragments/ai.yaml`,
`docs/ai/` (AI pack format and JSON Schema), `tests/test_ai_*.py`, `tests/ai_fixtures.py`, `tests/ui/ai*`.
Research date: 26 Nov 2026. Image tags and sizes were read from the registries' manifests (nothing pulled).

## 1. Runtime matrix

| Profile (blueprint 3.6) | GGUF models | Hugging Face (safetensors) | NPU |
|---|---|---|---|
| `amd-halo` (395, 495; gfx1151) | **Lemonade Server** container `ghcr.io/lemonade-sdk/lemonade-server:v2026.48.3` (amd64, 0.26 GB), llama.cpp **Vulkan (RADV) by default**, ROCm selectable | **vLLM ROCm** `rocm/vllm:rocm10.2.0_ubuntu24.04_py3.14-pytorch_2.14.0_vllm-0.32.0` (23 GB; AMD lists gfx1151 for it), only when chosen or a safetensors model is added | Lemonade + FastFlowLM **on the host** (S7), joined when S7 reports it ready |
| `amd` (discrete Radeon) | same | same (gfx in AMD's list) | - |
| `nvidia-gb10` (aarch64) | llama.cpp `server-cuda13-b12723` (arm64 2.75 GB) | **NVIDIA's container** `nvcr.io/nvidia/vllm:26.11-py3` (arm64 11.6 GB), on by default | - |
| `nvidia` | llama.cpp `server-cuda13-b12723` | `vllm/vllm-openai:v0.34.0` (CIPHER's version) for GPUs with 16 GB or more | - |
| `cpu` (or a GPU without its driver) | llama.cpp `server-b12723` (amd64/arm64 0.3 GB) | - | - |

* **Lemonade on Linux** (lemonade-server.ai): official container image since v10; inside it llama.cpp CPU/ROCm/Vulkan
  work with `/dev/kfd` + `/dev/dri` and the host's render/video GIDs. Its llama.cpp builds are downloaded on first
  use into `/opt/lemonade/llama` - bind-mounted from `/srv/ai/runtimes/lemonade/llama`, so an AI pack can carry them
  (`runtimes[]`) for an offline machine. Quorate writes Lemonade's `config.json`: `broadcast: false` (Lemonade 10+
  announces itself on UDP 13305 otherwise; CIPHER found this), `offline` on DOD, `extra_models_dir: /models` (GGUF
  files there are served as `extra.<file>`; that name comes from CIPHER's Lemonade integration, not yet seen on a
  real 2026.48 Lemonade). Latest release v2026.48.3 (25 Nov) ships Fedora 43/44 RPMs, not 45.
* **NPU on Linux**: Lemonade's FLM guide (11 Mar 2026): XDNA 2 (Ryzen AI Max 300/400) needs kernel 7.0+ `amdxdna`
  (or `amdxdna-dkms`), NPU firmware 1.1+, XRT (`libxrt-npu2`) and a high memlock; containers are not covered. So
  the NPU is a host Lemonade that S7 installs; the router reaches it at `host.docker.internal:13305` (the container
  has `host-gateway`). EL 10's 6.12 kernel has no `amdxdna`: no NPU on DOD unless S7 brings DKMS.
* **vLLM ROCm on gfx1151**: AMD's ROCm docs list Ryzen AI Max (gfx1151) among vLLM's supported targets with the
  10.x images; the 10.2 compatibility matrix lists Ryzen APUs on **Ubuntu 24.04/26.04 only** (kernel 7.0), no RHEL.
  On Fedora 45 / AlmaLinux 10 the container brings ROCm and only the host's `amdgpu`/KFD matter: best effort,
  said in the form. Vulkan stays Lemonade's default because it needs only `/dev/dri`.
* **llama.cpp** router mode: one `llama-server` with `--models-preset /config/presets.ini` (one section per model,
  `model`, `mmproj`, `embeddings`, `c`, `load-on-startup` for the default) and `--models-max`.
* **No host ports for the runtimes**: they are on the shared network `quorate`, each with its own API key (stack
  secrets); only the router publishes `127.0.0.1:8000`, Open WebUI `127.0.0.1:8001` (both behind the gateway).
* **Default on** where AI runs well (a GPU or NPU profile, or 32 GB+); a small processor-only box gets AI when the
  person turns it on.

## 2. One endpoint

`https://ai.<domain>/v1` (gateway route `ai`), `http://127.0.0.1:8000/v1` on the host, `http://ai-router:8000/v1`
for containers (CIPHER, Open WebUI). A small router of our own (`_ai/router.py`, standard library) in Red Hat's
UBI 10 Python image (`registry.access.redhat.com/ubi10/python-312-minimal:10.3`, 0.06 GB; its OpenSSL follows the
host's FIPS mode, which matters because keys are checked by SHA-256). Why not LiteLLM: per-person keys there need
PostgreSQL and a 1+ GB image, and it would be the biggest unaudited piece on a DOD box.

* Routes by the body's `model` to the runtime that serves it (`routes.json`, rewritten on every change, reloaded
  by the router within 2 s); rewrites the model name both ways; streams SSE through; `/v1/models` lists models
  and agents; `/v1/embeddings` defaults to the embedding model; a runtime that is down is a 503 in plain words.
* **Keys**: `qai-` + 32 random bytes; only SHA-256 hashes are stored (`/etc/quorate/ai/keys.json` 0600, the router's
  copy 0640). Shown once (`secret` of `create_key`). Services get their own key from `ctx.secrets`
  (`ai.key.open-webui`, `ai.key.cipher`). Usage (requests, last use) per key in the router's state.
* One JSON line per request to stdout (journal through Docker): key id, owner, Open WebUI's user header, model,
  runtime, status, time - never prompts.
* **Agents** = model + instructions + tools + knowledge (`/var/lib/quorate/ai/agents.json`). Each is a model id on
  the endpoint; the router adds the instructions and, when the agent has tools, runs the tool calls itself (MCP
  Streamable HTTP client, at most 8 rounds) - so the same agent works in Open WebUI, CIPHER and curl. Defaults:
  *Quorate Assistant* (files), *Researcher* (web + files, consumer), *CIPHER analyst* (cipher + files, when the
  CIPHER provider is there; "treat as CUI" on DOD). Tools: `files` (our read-only MCP server over the knowledge
  folder and one shared folder chosen in Setup, path-checked), `web` (consumer: SearXNG `2026.11.23-a7163d091` +
  our MCP server; `fetch_page` refuses private addresses), `cipher` (S5's MCP URL).
* **Open WebUI** `ghcr.io/open-webui/open-webui:v0.7.2-slim` (1.3 GB): its only connection is the router
  (`ENABLE_OLLAMA_API=false`), RAG embeddings through the router, SSO through stack.json `oidc` (client
  `open-webui`, redirect `/oauth/oidc/callback`, `OPENID_PROVIDER_URL` = issuer + `/.well-known/...`, roles from the
  `groups` claim: `quorate-admins` admin), telemetry off, `OFFLINE_MODE` on DOD/offline.
* Provider `ctx.provide("ai")`: `status(ctx)` -> `{base_url, host_url, public_url, models, agents, default,
  embedding}`, `key(ctx, service)`.

## 3. Models: packs, links, catalogue

* **AI pack**: `docs/ai/quorate-ai-pack.md` + JSON Schema. SHA-256 and size for every file; detached ECDSA/RSA
  signature over the manifest, checked with `openssl dgst -sha384 -verify` against `/etc/quorate/ai/trusted-keys/`.
  Copy and hash in one pass; the file gets its name only when the hash matches. Policy `checked` (default) or
  `required`.
* **USB**: a udev rule (written by the module, removed when switched off) starts a scan unit 4 s after a USB
  filesystem appears; results in `/run/quorate/ai-usb.json` (0644, also `usb_packs` in the summary) and a banner on
  the AI page. Unmounted drives can be opened read-only (`ro,nosuid,nodev,noexec`) from the page. Nothing is
  imported without a click.
* **Hugging Face link**: any usual link form (`/tree`, `/blob`, `/resolve`, `hf://`, `org/repo:Q8_0`, `@rev`); the
  API's file list at the repository's **commit** (pinned); GGUF: MXFP4, else Q4_K_M, better ones only when small
  next to the budget, split files kept together, `mmproj` added for vision models; safetensors only where vLLM can
  run. Downloads resume with HTTP Range from `<file>.part`, check the LFS SHA-256, never send the token to the CDN
  host a redirect points to. Gated models: a token for one download (a temporary secret, deleted after) or kept as
  `ai.hf-token`. An internal mirror can replace huggingface.co (`hf_endpoint`).
* **Catalogue** (`_ai/catalogue.py`): Apache-2.0 models at pinned revisions with sizes/hashes from the HF API:
  gpt-oss 120B (MXFP4 GGUF 63.4 GB; safetensors for vLLM), gpt-oss 20B, Qwen3.6 35B-A3B Q4_K_M, Qwen3.8 27B, Qwen3.5
  4B, Qwen3 Embedding 0.6B. **Starter set**: Halo 128 GB: gpt-oss 120B + Qwen3.6 35B-A3B + embeddings; GB10:
  gpt-oss 120B on vLLM + Qwen3.6 + embeddings; 40-90 GB: Qwen3.6 + gpt-oss 20B; small: Qwen3.5 4B. From the
  installer's AI pack first, else downloaded in the background (consumer default; DOD: off).
* **Budget**: unified memory minus a reserve (15 %, at least 8 GB; S7's GTT/TTM limit caps it); discrete: 92 % of
  VRAM; CPU: half. A model needs weights x 1.08 + 2 GB (embeddings x 1.1 + 0.5).
* **Jobs**: `systemd-run --unit quorate-ai-job-<id>` running `quorate-setup action ai-models run_job` (one at a time,
  `/run/quorate/ai-jobs.lock`); progress in `/var/lib/quorate/ai/jobs/<id>.json`, polled by the page; cancel keeps
  the `.part` to resume. In the dry run jobs wait unless `wait: true`.
* **Provenance**: `/var/log/quorate/ai-provenance.jsonl` (0640, append) and `logger -t quorate-ai -p
  authpriv.notice`: who, when, host, edition, action (import, download, remove, trust_key), source (`usb:<pack>@<v>`
  or `hf://repo@commit`), files with SHA-256, signature state and key.

### Fixes after the R1 review (F1, wave 4; details and tests in `docs/review/R1.md`)

* **Pack destinations** (R1-001): every `path` (and a Hugging Face file name) is a plain relative name checked in
  the manifest and again at write time (`pack.safe_dest`: no link or non-folder on the way, `realpath` inside the
  model's or agent's folder, `O_NOFOLLOW`). A pack writes only under `/srv/ai/{models,knowledge,runtimes}`.
* **Signatures** (R1-001): `signatures: required` is the DOD default; on consumer editions an unsigned (or unknown
  publisher's) pack needs `import_pack {"confirm_unsigned": true}` (the AI page asks; the wizard imports only signed
  packs and points to the AI page for the rest). The installer's pack is trusted like the install media.
* **Pack images** (R1-002): only `quorate-pack/<pack id>/…`, or a model server's image from a signed pack; the
  archive's names are read before `docker load`, a name Docker reports otherwise is removed and the import stops.
* **Tools** (R1-007/R1-017): `ai-mcp-files` sits on the stack's internal `tools` network with the router only; both
  tool servers need the router's bearer key (`ai.mcp-key`, sent per tool from `routes.json`). "Folder the agents may
  read" is normalised and refuses app data, the stacks, top folders, `,`/`=`/`..`, and on DOD `/srv/files`; its help
  says everyone who can chat can read it.
* **Web tool** (R1-008): only global addresses (not the tailnet, NAT64, 6to4, ULA, mapped), every redirect checked,
  the connection pinned to the checked address, ports 80/443.
* **Open WebUI** (R1-011): `ENABLE_SIGNUP=false`; its administrator (`admin@<domain>`, password `ai.chat-admin`,
  shown in Setup > AI) comes from `WEBUI_ADMIN_*` at its first start.
* **Router log** (R1-015): `who` is the key's owner; Open WebUI's user header only as `reported_user`, only for
  Open WebUI's own key.

## 4. Tests and screenshots

`python3 -m pytest tests/test_ai_*.py` (136 tests: runtime choice for every target machine and S7's status shape,
budget and starter sets, quantisation picker, links, a fake Hugging Face with a CDN on another host name / broken
connections / Range / gated models, packs with real openssl ECDSA P-384 signatures, tampering, bad checksums,
unsafe archives, the router with a fake model server and a real MCP server, the modules on Halo/GB10/RTX/CPU and
DOD). `tests/ui/ai.test.mjs` (jsdom, on `tests/ui/ai/fixtures.json` generated from the modules by
`make-fixtures.py`). Screenshots: `python3 tests/ui/ai/screenshots.py` -> `/opt/quorate-dev/shots/quorate2/ai/`.

Wave-1 tests edited minimally (same change as S2/S5): `test_core_stacks.py::test_filtering_by_edition_and_arch`
(a subset check), `test_quorate.py::test_ports_published_are_in_the_firewall_service` (127.0.0.1 ports need no
firewall opening).

## 5. Open questions / gaps

* Nothing ran on real hardware or a real container (rules): Lemonade's `extra.<name>` ids, llama.cpp preset keys
  `embeddings`/`mmproj`, and NGC vLLM's command line are from documentation; first real run must confirm.
* vLLM serves one model at a time (`serve` action switches it); no automatic swapping yet.
* Open WebUI does not show the agents' tool calls (the router runs them); its own tool servers are not wired.
* No usage limits per key yet (usage is counted only).
* The NPU path depends on S7 installing a host Lemonade with FastFlowLM and reporting `npu.endpoint`.
