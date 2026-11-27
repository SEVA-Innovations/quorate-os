# CIPHER inside Quorate (S5)

Owner: S5, wave 2. Files: `src/quorate/modules/cipher.py`, `src/quorate/modules/_cipher_kit.py`,
`src/stacks/cipher/` (image list for the offline build only), `src/cipher/` (kit folder, git-ignored zip),
`rpms/quorate-cipher.spec`, `editions/fragments/cipher.yaml`, `build/cipher-images.sh`, the CIPHER card of
`src/cockpit/quorate/pages/apps.js`, `tests/test_cipher_*.py`, `tests/ciphertools.py`, `tests/ui/apps*`.
CIPHER is SEVA Innovations' proprietary software: nothing of it is in this repository, its scripts are run unchanged
from the installed kit, and images or packages carrying it are for SEVA Innovations' own builds only. Checked against
CIPHER 0.20.1 (`/opt/quorate-dev/cipher`, kit `CIPHER-0.20.1.zip`), 26 Nov 2026.

## 1. Install, start, settings

* **Where**: `/srv/cipher` (choice `folder`, under /srv, /opt, /data, /mnt, /home or /var/lib). The folder name is
  CIPHER's compose project and image prefix (`cipher-api:0.20.1`). A folder that holds anything else is refused.
* **Kit**: the `quorate-cipher` package's zip in `/usr/share/quorate/cipher/` (DOD editions), or the zip/folder the
  person names (`kit_path`; consumer editions do not carry the kit). Zips with paths outside their folder or links
  are refused; CIPHER's own state names (`.env`, `PASSWORDS.txt`, `logs/`, ...) are never copied from a kit.
* **First install** copies the kit; **Apply never updates** an installed CIPHER (an update stops recordings):
  it only says a newer kit is ready. Updates are the `update` action (below).
* **Start**: `bash scripts/linux-amd64.sh start` with no terminal (CIPHER takes its unattended answers),
  `CIPHER_WEBRTC_HOSTS` = the LAN address. Before it, CIPHER's `.env` gets Quorate's values the way CIPHER's own
  `kit_env_put` writes them (made from `.env.example` the first time; CIPHER's `gen-secrets.sh` makes every secret):

| Key | Value | Why |
|---|---|---|
| `CIPHER_HTTP_PORT` | `127.0.0.1:8190` | CIPHER publishes `${CIPHER_HTTP_PORT}:80`; its `kit_port` reads the port after the last `:`. No override needed. Gateway route `cipher` -> `http://127.0.0.1:8190` (websocket, no body limit, 1 h). |
| `CIPHER_TLS` | `0` | TLS is the gateway's (system OpenSSL, FIPS on DOD). |
| `CIPHER_ADMIN_SETUP` | `browser` | No password is made; `gen-secrets.sh` makes `CIPHER_SETUP_CODE` and the first visit asks for the administrator. |
| `CIPHER_SELF_REPAIR_CRON` | `0` | Quorate Heal runs CIPHER's self-repair check (section 3). |
| `CIPHER_AI_SETUP` | `no` | CIPHER never installs Lemonade by itself (Ubuntu PPA / GitHub); Quorate's AI module owns it. |
| `CIPHER_GPU` | `nvidia` / `cpu` | `nvidia` only when the profile is NVIDIA and Docker has the NVIDIA runtime or CDI spec; AMD runs the containers on the processor (CIPHER's AMD path is Lemonade on the host, `amd` mode would only try to install it). |
| `CIPHER_CHAT_ENGINE` | `ollama` with Quorate's AI, else `auto` (NVIDIA only) | No second vLLM next to Quorate's on the GB10 (CIPHER's takes all but 24 GB). |
| `LEMONADE_URL`, `LEMONADE_API_KEY` | from `ctx.provider("ai")` | `http://host.docker.internal:<port>`; taken back when Quorate's AI goes, a hand-set value is kept. |
| `MEDIAMTX_WEBRTC_ENABLED`, `GOPRO_RTMP_BIND`, `GOPRO_RTMP_ALLOWED_CIDRS` | choices | Live video (WebRTC, UDP/TCP 8189) default on consumer, **off on DOD** (MediaMTX's DTLS is not FIPS-validated; live video then comes as LL-HLS through the gateway). GoPro RTMP 1935 off unless chosen, with an allow-list. |

* **`docker-compose.user.yml`** (CIPHER's documented hook, merged last, never replaced by its updates): label
  `com.quorate.heal=cipher` on every base service, and with live video off MediaMTX's ports `!override` to
  `127.0.0.1:8189`. A file without Quorate's first line is the person's: left alone, with a warning.
* **Proof**: `tests/test_cipher_scripts.py` runs CIPHER 0.20.1's real `linux-amd64.sh start` and `down` on a
  temporary copy of the kit with a fake `docker`/`curl`: the setup code is generated, `127.0.0.1:8190` is used for
  its health check and sign-in box, `docker-compose.user.yml` is in every compose call, no GPU overlay, no sudo/apt.

## 2. The setup code: shown once, never logged

Every line of CIPHER's output passes `Redactor` before it is shown or written: known values from `.env` (setup code,
passwords, keys), any `XXXX-XXXX-XXXX-XXXX`, hex of 32+ characters, `password:`/`setup code:` values. The code is
only in CIPHER's own root-only files (`.env`, `PASSWORDS.txt`) and in the result of the action `show_sign_in`
(`secret`), which asks CIPHER first (`api.cli first-admin-needed`) and gives the code only while there is no
administrator. Status, health, setup.json, setup.log and the update log never hold it (tests check every file).

## 3. Quorate Heal and CIPHER's self-repair do not fight

* One scheduler: CIPHER's cron entry is not made (`CIPHER_SELF_REPAIR_CRON=0`; an existing one is removed). The
  module's `health()` (every 2 minutes) runs `linux-amd64.sh heal --quiet` only while an administrator switched
  self-repair on in CIPHER (`ai-state/self-repair.json`), so CIPHER's own rules (2 bad checks, 3 restarts/h, never
  during an update) decide restarts of CIPHER's containers.
* `health()` itself only reports (cipher-db/api/proxy, `GET 127.0.0.1:8190/api/health`); its service has no `unit`
  and `restart: false`. During an update (Quorate's lock or CIPHER's `.cipher-updating`) it reports "being updated".
* **Gap (A1)**: Quorate Heal's generic check still restarts any compose container unhealthy for 4 minutes. It must
  skip containers labelled `com.quorate.heal` (the label is already on CIPHER's), or it can restart CIPHER mid-update.

## 4. Updates, capture stations

* `update {kit_path, when_idle, force}` checks the kit (newer, unless `force`), writes a request (0600) and starts
  `systemd-run --unit=quorate-cipher-update ... quorate-setup action cipher update_run` (it survives a closed
  browser). `update_run` holds `/run/quorate/cipher-update.lock`, loads the new version's offline images if present,
  runs CIPHER's `update <kit> --yes [--when-idle]` (backups, build first, rollback by itself) and writes the redacted
  output to `/var/log/quorate/cipher-update.log` (0600). `update_status {offset}` serves it to the page.
* `add_capture_account {name}` (blueprint 3.9a): CIPHER has no command for it, so a short script goes on stdin to
  `docker exec -i cipher-api python3 -` and uses CIPHER's own code as `api/cli.py reset-password` and
  `routers/users.py create_user` do: user `capture-<name>`, role **operator** (CIPHER's least role that may start and
  stop recordings), password from CIPHER's `new_passphrase`, audit `user.create` by "quorate". The password returns
  on stdout only, once, as `secret`. Also `list_capture_accounts`, `remove_capture_account` (switch off + sign out).

## 5. Air gap (DOD offline images)

CIPHER builds its images from Dockerfiles that download Python, Node, CUDA packages and models: they cannot be built
offline. So **the images are built at ISO build time and carried like the other stack images**:

1. `build/cipher-images.sh --kit CIPHER-<v>.zip --arch x86_64|aarch64 [--variant cpu|nvidia]` (online, Docker)
   copies the kit to `src/cipher/kit/` for the spec, builds with CIPHER's compose files for that variant
   (`CIPHER_IMAGE_PREFIX=cipher`, tag = version), pulls postgres:16/redis:7, makes `cipher-models:<v>` (the Whisper
   models CIPHER otherwise downloads at the first start, labelled with the variant) and saves every image of
   `src/stacks/cipher/compose.yaml` into `$QUORATE_OUT/image-cache-<arch>/` under the offline build's archive names.
2. `./build.sh --edition dod-server --offline` finds them in the cache (fragment `cipher`: `stacks: {dod: [cipher]}`).
3. On the machine the module loads them (`quorate-images load`), writes CIPHER's `.cipher-built-version` when all of
   CIPHER's images are there (so its start builds nothing) and seeds the model cache once.

Sizes (estimates; nothing was built here): x86_64 `cpu` about 19 GB of images (api 5-7 GB per CIPHER's notes,
ollama with mistral:7b ~7.5 GB, worker ~3 GB twice, the rest ~2.5 GB) plus 1.5 GB of models, **12-14 GB as zstd
archives** on the ISO; aarch64 `nvidia` (GB10) 30-40 GB with CUDA images (vLLM `cipher-llm` is not carried: the GB10
uses Ollama chat or Quorate's AI offline). One variant per architecture and ISO (x86_64 = processor/AMD, aarch64 =
NVIDIA); a GPU change later needs a rebuild online (the module tries once, falls back, `retry_build`).

## 5a. Online installs and the Quorate Master: the first start builds the images (M5, wave 4)

The online install images and the Quorate Master carry the CIPHER kit package (DOD entries; the Master only with
`--with-cipher`) but not CIPHER's images (12-14 GB x86_64, 30-40 GB GB10: too big for the Master's build host and
pointless twice). So the first Apply of CIPHER builds them with CIPHER's own start script, from the internet:

* **The Control Center says so before it starts**: Setup > CIPHER shows an info block (key `online`) while the images
  are not on the machine; `status.modules.cipher.images = {ready, online: {disk, time, sources: [{what, hosts}],
  hosts}}`; the Apps page's CIPHER card shows "CIPHER's first start needs the internet" with the same list (and "Not set
  up yet" / "CIPHER <version> is ready to set up" when the kit came with Quorate, instead of "waits for its kit").
* **What it reaches** (read from CIPHER 0.20.1's Dockerfiles and compose files, all HTTPS/443): Docker Hub
  (`registry-1.docker.io`, `auth.docker.io`, `production.cloudflare.docker.com`: python, node, caddy, ollama, mediamtx,
  alpine, postgres, redis), `deb.debian.org`, `dl-cdn.alpinelinux.org`, `pypi.org`, `files.pythonhosted.org`,
  `download.pytorch.org`, `registry.npmjs.org`, `api.nuget.org` (ONNX Runtime), `registry.ollama.ai` (mistral:7b),
  Hugging Face (`huggingface.co`, `cdn-lfs.hf.co`, `cas-bridge.xethub.hf.co`: the Whisper models at the first start);
  NVIDIA builds also `developer.download.nvidia.com`, the Ubuntu archives and GitHub (CTranslate2 on ARM64). About
  20 GB on disk (30-40 GB with an NVIDIA GPU), 30-90 minutes. CDN names behind these can change: the build log names
  the server if a download stops.
* **Apply checks first**: before that first start it probes `registry-1.docker.io`, `deb.debian.org`, `pypi.org` and
  `huggingface.co` (curl, 15 s each). If one cannot be reached it stops with the names (on DOD: "with the egress
  allow-list on, allow the names listed above in Network") instead of failing deep inside CIPHER's build; CIPHER stays
  installed with its settings and the next Apply tries again. Once the images exist (state `built_gpu`), nothing is
  probed or shown any more.
* The other stacks (DOD agent, file, identity services) pull their images at their first start the same way: the
  Apply log names the registries ("its images are downloaded from docker.io, quay.io: this needs the internet"), and a
  failed start names the hosts an egress allow-list must hold (`stacks.REGISTRY_HOSTS`).

## 6. EL 10 (DOD), FIPS, SELinux - what of CIPHER's Ubuntu habits matters

* `apt-get`/`sudo apt install` (Docker, compose, buildx, NVIDIA toolkit, unzip): only reached when something is
  missing. Quorate installs Docker CE + compose + buildx plugins, unpacks the kit itself (Python), sets `CIPHER_GPU`
  so the NVIDIA-toolkit offer never runs, runs as root (`kit_sudo` then needs no sudo).
* Lemonade install (PPA / GitHub) and the `ufw` hint: never run (`CIPHER_AI_SETUP=no`, `CIPHER_GPU=cpu` on AMD).
* `python3` only (0.20.1 fixed `python` in its scripts; EL 10 has 3.12). `crontab` not needed. `hostname -I` works on
  EL; Quorate passes `CIPHER_WEBRTC_HOSTS` anyway. CA trust paths matter only with `CIPHER_TLS=1` (off).
* FIPS: CIPHER's containers use their own (Debian/Alpine/Go) crypto, **not FIPS-validated** (JWT, password hashing,
  MediaMTX DTLS). CUI in transit is protected by the gateway (system OpenSSL, FIPS) and CIPHER's own hop is loopback;
  WebRTC (non-FIPS DTLS on the LAN) is off by default on DOD. Say this in the SSP; it is not "CIPHER is FIPS".
* SELinux: Docker CE runs without `selinux-enabled`, so CIPHER's bind mounts work. If S4 turns it on, CIPHER's
  compose files need `:z` labels (a CIPHER change).
* Camera RTSP pulls are CIPHER's and unencrypted: the camera network must be isolated (CIPHER's own rule).

## 7. What CIPHER should change (for Jim)

1. `api.cli create-account NAME --role ROLE` (password on stdout, like `reset-password`), `disable-account`,
   `list-accounts --json` - so Quorate stops using CIPHER's internals for capture stations.
2. A **capture** role: start/stop recording and live captions only (no delete, AI, settings, other recordings).
   Today the least role that can record, operator, can also delete recordings and configure cameras.
3. Updates offline: `kit_prebuild` always builds; skip the build when the new version's images are already loaded.
4. Generic OpenAI-compatible endpoints (`CIPHER_OPENAI_URL` + key for chat, `/audio/transcriptions` for ASR), so
   CIPHER can use Quorate's vLLM/llama.cpp endpoint, not only Lemonade/Ollama/its own cipher-llm; and a switch to not
   start `cipher-ollama` (saves ~7.5 GB on air-gapped images).
5. Behind a front door: `CIPHER_PUBLIC_URL` for the addresses it prints (its box says `http://<lan-ip>:8190/`, which
   other devices cannot reach) and a Caddy `trusted_proxies` setting, so the audit log and sign-in limit see the real
   client address instead of the Docker gateway.
6. Linux GPU switch: `linux-amd64.sh` does not record what its images were built for (`.cipher-built-gpu` is
   Windows-only); a change between CPU and NVIDIA keeps the old images.
7. `:z` on bind mounts (SELinux with Docker's `selinux-enabled`), EL/Fedora wording in its messages (`dnf`, not apt).

## 8. Open / requests

* A1: Heal skips `com.quorate.heal` containers; the stacks module should drop keys of stacks it does not own.
* S3: `ctx.provider("ai").endpoint(ctx)` -> `{"engine", "url", "lemonade_url", "api_key_secret"}`; Lemonade must
  listen on Docker's bridge for containers (host.docker.internal); CIPHER's heal may restart `lemond.service`.
* S2: logins kind `capture` calls `cipher add_capture_account {name}` / `remove_capture_account {name}`.
* A2: an extra-images hook instead of the `src/stacks/cipher` manifest; a pre-check that local images are in the
  cache before downloading packages; ISO files over 4 GiB (the ollama archive) need ISO level 3 / UDF.
* Not done here (rules): no CIPHER image was built, nothing ran on a real machine or the GB10.
