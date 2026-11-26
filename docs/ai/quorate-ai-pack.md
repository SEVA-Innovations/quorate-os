# Quorate AI pack (`quorate-ai-pack/1`)

An AI pack brings models, agents and, optionally, runtimes, container images and driver packages to a Quorate
server without the internet: a folder on a USB drive (at the top of the drive or one folder down), or
`quorate-ai-pack/` on the offline installer. JSON Schema: [`quorate-ai-pack.schema.json`](quorate-ai-pack.schema.json);
a full example: [`quorate-ai-pack.example.json`](quorate-ai-pack.example.json). The server checks the same rules
with the standard library (`src/quorate/modules/_ai/pack.py`).

```
FIELDKIT/
  quorate-ai-pack.json          the manifest (this format)
  quorate-ai-pack.json.sig      optional: detached signature over the manifest's bytes
  models/gpt-oss-20b-MXFP4.gguf
  knowledge/sop-reporting.md
  runtimes/lemonade-llamacpp-vulkan.tar.gz
  images/vllm-openai-v0.34.0-arm64.tar
  drivers/fedora45/x86_64/*.rpm
```

## Manifest

| Key | |
|---|---|
| `format` | `"quorate-ai-pack/1"` |
| `id`, `title`, `version`, `created`, `publisher` | `id`: lower-case letters, digits, `.`, `_`, `-` |
| `models[]` | `name` (the model's id on the endpoint), `title`, `kind` (`chat`, `embedding`, `rerank`, `vision`, `speech`, `other`), `format` (`gguf`, `safetensors`, `flm`), `source` + `sha256` + `size` **or** `files[]` (`{source, path, sha256, size}`: split GGUF, a safetensors folder), `quant`, `license`, `default` (the default chat model after the import), `profiles` (only on these machines: `amd-halo`, `amd`, `nvidia-gb10`, `nvidia`, `cpu`), `runtime: {prefer: [lemonade, llamacpp, llamacpp-cuda, vllm, vllm-rocm, npu], ctx, args: {"n-gpu-layers": 999}}` |
| `agents[]` | `id`, `name`, `description`, `model` (empty: the default), `instructions`, `tools` (`files`, `web` on consumer editions, `cipher` when CIPHER is there), `knowledge[]` (`{source, path, sha256, size}` copied to `/srv/ai/knowledge/<agent>/`) |
| `runtimes[]` | `{name, target: "lemonade", source, sha256, size}`: a tar of Lemonade's llama.cpp builds for an offline machine |
| `images[]` | `{ref, arch, source, sha256, size}`: `docker save` archives (the vLLM images are not on the offline installer). R1-002: `docker load` keeps the archive's own names, so the archive's `manifest.json` / `repositories` / `index.json` names are read first and must all be `ref`; `ref` is either the pack's own `quorate-pack/<pack id>/<name>:<tag>`, or the image of a model-server stack (vLLM, llama.cpp, Lemonade) **from a signed pack** only. Any other Quorate image (Dockge, Portainer, Watchtower, Keycloak, the AI router's) or other name is refused before anything is copied; a name Docker reports that the archive hid is removed again and the import stops |
| `drivers[]` | `{name, kind, source, sha256, size, for: {base, profile, arch}}`: handed to the ai-drivers module (S7) |

`source` is a path inside the pack (no `..`, not absolute) or `hf://<org>/<repo>/<file>@<revision>`: such a file is
downloaded from Hugging Face during the import (only where links are allowed) and checked against the manifest's
SHA-256. Every file has its SHA-256 and size; nothing else in the manifest is trusted without them.

`path` (a model file's or knowledge file's place in its folder; default: the last part of `source`) is checked as
strictly as `source`, in the manifest and again when the file is written (R1-001: the import runs as root): plain
names only (letters, digits, `. _ - + @ =`, no leading dot), no `..`, `.` or empty parts, not absolute, no backslash
or control characters, at most 8 folders deep; nothing between the folder Quorate made and the file may be a
symbolic link or anything but a folder, and the copy is written with `O_NOFOLLOW`. Files from a Hugging Face
repository's file list follow the same rules. A pack can only write under `/srv/ai/models/<format>/<model>/`,
`/srv/ai/knowledge/<agent>/` and `/srv/ai/runtimes/lemonade/` (runtime archives, extracted member by member).

## Signing (FIPS-friendly)

ECDSA P-384 (or P-256, or RSA 3072+) and SHA-384, with the system OpenSSL - FIPS-approved algorithms, so a DOD
server checks it in FIPS mode:

```sh
openssl ecparam -name secp384r1 -genkey -noout -out publisher.key          # once, kept offline
openssl ec -in publisher.key -pubout -out publisher.pem                     # give this to the servers
openssl dgst -sha384 -sign publisher.key -out quorate-ai-pack.json.sig quorate-ai-pack.json
```

The manifest holds every file's SHA-256, so the one signature covers the whole pack. The server: AI page > Add a
model > USB > Trusted publishers (action `add_trusted_key`, stored in `/etc/quorate/ai/trusted-keys/`). Results:
`valid` (a trusted key verifies it), `invalid` (keys are configured, none verifies it: refused), `untrusted`
(signed, no trusted key yet: treated as unsigned, with a warning), `unsigned`. Setup > AI models > Signed packs
`required` refuses everything but `valid`; it is the **default on the DOD editions**. With `checked` (the consumer
default) an `unsigned` or `untrusted` pack is imported only when the administrator confirms that one import on the
AI page (`import_pack` with `"confirm_unsigned": true`; without it the action answers `ok: false` with
`values.needs_confirm`, and the job checks again). The pack the offline installer copied to
`/var/lib/quorate/ai-pack` (root-only, from the install media) is trusted like the media and needs no signature.

## Import

`quorate-setup action ai-models import_pack < {"path": "/run/media/<user>/<drive>/quorate-ai-pack.json"}` (the
Control Center does this; add `"wait": true` on the command line to run it in the foreground). It checks the
manifest and the signature, skips models this machine cannot run (no runtime for the format, other `profiles`),
checks the free space, copies each file while hashing it (a file appears under `/srv/ai/models` only when its
SHA-256 matches), registers the models with this machine's runtime, creates the agents, unpacks runtimes, loads
images, hands drivers to S7's module, and writes one provenance line per model to
`/var/log/quorate/ai-provenance.jsonl` and the journal (`journalctl -t quorate-ai`).
