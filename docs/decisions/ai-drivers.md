# AI drivers and AI devices (S7)

Owner: S7, wave 2. Blueprint 1.3 ("automatic hardware scan and drivers, offline and online"; "AI-capable devices").
Research date: 26 Nov 2026. Nothing here has run on real hardware (blueprint 4.6): everything is dry-run tested, the
join protocol and certificates with the real OpenSSL in a temporary folder.

| Path | What |
|---|---|
| `src/quorate/modules/ai_drivers.py` | module `ai-drivers` (order 57, always on): scan, plan, install, packs, MOK, memory; provider `ai-drivers` |
| `src/quorate/modules/ai_devices.py` | module `ai-devices` (order 58, optional, off until the first device): workers' CA, join service, actions; provider `ai-devices` |
| `src/quorate/modules/_ai_join.py` | the join service (stdlib only, runs as `quorate-ai-join.service`) and its logic: codes, CA, registry |
| `src/ai-worker/linux/` | `quorate-ai-worker.sh` (+ the Python agent `quorate_ai_worker.py`, shipped in the same file) |
| `src/ai-worker/windows/` | `quorate-ai-worker.ps1` (PowerShell 5.1+, ASCII, CRLF) and `quorate-ai-worker.cmd` (double-click, elevates) |
| `rpms/quorate-ai-worker.spec` | the worker templates to `/usr/share/quorate/ai-worker/` |
| `build/driver-pack.sh` | builds an offline driver pack (`--dry-run` prints the plan) |
| `editions/fragments/ai-drivers.yaml` | always-installed bits + copying the image's driver pack to the installed system |
| `src/cockpit/quorate/pages/ai-hardware.js` + `.css` | the AI hardware page |
| `tests/test_ai_drivers_*.py`, `tests/test_ai_devices_*.py`, `tests/ai_fixtures.py`, `tests/ui/ai-hardware.test.mjs`, `tests/ui/ai_hardware_*.py`, `tests/ui/harness/ai-hardware-cockpit.js`, `tests/ui/fixtures/ai-hardware-*.json` | tests, fixtures, screenshots |

## 1. Support matrix

| Machine × base | GPU | NPU (XDNA 2) | Runtime path (recommendation to S3) |
|---|---|---|---|
| Ryzen AI Max+ 395, **Fedora 45** (kernel 7.3.4) | amdgpu in-kernel, `amd-gpu-firmware`; Vulkan (Mesa RADV) always; **ROCm 7.2 from Fedora** (built for gfx1151 by Fedora's HC SIG; AMD itself supports gfx1151 only on Ubuntu/Windows) | amdxdna in-kernel; firmware in `amd-gpu-firmware` (needs >= 1.1.0.0); **XRT is packaged from Fedora 46 on** -> Quorate's driver pack carries a rebuild for 45 | Lemonade 11.5 (Fedora package; llama.cpp on ROCm/Vulkan, FastFlowLM on the NPU); vLLM on ROCm = community |
| 395, **AlmaLinux 10.3** (kernel 6.12.0-264) | amdgpu with Red Hat's DRM backports (gfx1151 fixes need 6.18.4-level KFD; unverified on EL); Vulkan; ROCm 7.2 from **EPEL 10** (default) or AMD's ROCm 10.2 repo (`amdrocm10.2-gfx1151`, unsupported by AMD on RHEL) | **not in the 10.3 kernel**: AMD's xdna-driver DKMS from a driver pack (MOK-signed under Secure Boot); in-kernel from EL 10.4 (CentOS Stream 10 enabled it in kernel-6.12.0-274); XRT in EPEL 10.4 | llama.cpp (Vulkan; ROCm best effort) in a container: Lemonade is not packaged for EL |
| Ryzen AI Max+ PRO 495 (Gorgon Halo) | same as 395 (gfx1151); GPU share capped at 160 GB (blueprint 1.2) | needs Linux 7.4 (A1's note): blocked until Fedora's 7.4 update; EL: later | as 395 |
| NVIDIA GB10, **DGX OS 7** (Quorate layer) | driver R580 + CUDA 13 and the NVIDIA Container Toolkit come with DGX OS; ai-drivers only checks Docker's runtime/CDI | - | vLLM (CUDA) in a container |
| GB10, experimental aarch64 installer (S6) | driver from S6's gb10 packages (shown as "from the system"); container toolkit from NVIDIA's repo (mine) | - | vLLM (CUDA) |
| NVIDIA dGPU, Fedora 45 | RPM Fusion `akmod-nvidia` + `xorg-x11-drv-nvidia-cuda` (Secure Boot: akmods key, MOK); `nvidia-container-toolkit` | - | vLLM + llama.cpp (CUDA) |
| NVIDIA dGPU, AlmaLinux 10 | **AlmaLinux's precompiled, Secure-Boot-signed** `nvidia-open-kmod nvidia-driver nvidia-driver-cuda` (no MOK); option: NVIDIA's CUDA repo `nvidia-open` (DKMS, MOK) | - | vLLM + llama.cpp (CUDA) |
| CPU only | nothing | - | llama.cpp on the CPU |

`amd_iommu=off` on the kernel line switches the NPU off (Lemonade's guide): the plan marks it blocked; Quorate's
memory tuning never sets it.

## 2. Unified memory (Halo)

AMD's documented method (ROCm "Strix Halo system optimization", `amd-ttm`): keep the BIOS carve-out small (0.5 GB) and
raise the TTM page limit (`pages = GB x 262144`). Quorate writes `/etc/modprobe.d/quorate-ttm.conf`
(`options ttm pages_limit=N page_pool_size=N`) and rebuilds **only the running kernel's** initramfs (`dracut -f`):
older kernels in the boot menu keep the default - a built-in way back. Presets: `kernel` (default ~50 %), `balanced`
(75 %, desktops' default), `ai` (all but max(8 GB, 10 %), servers' default; Gorgon Halo capped at 160 GB). Never
leaves under 4 GB. Rollback: action `memory_rollback` (or choose `kernel`) removes the file (backup kept). A
`ttm.conf` from amd-ttm or `amdgpu.gttsize` is reported, not touched.

## 3. Installs

Online: vendor repositories over HTTPS with their GPG keys (Fedora, EPEL, RPM Fusion, `almalinux-release-nvidia-driver`,
NVIDIA's CUDA repo, NVIDIA Container Toolkit's repo file written by Quorate, AMD ROCm 10.2). Offline:
`dnf --disablerepo=* --repofrompath=quorate-driver-pack,file://<pack>/rpms` with `gpgcheck=1` and the pack's keys.
`source` = auto (pack if it has everything, else internet), offline, online. During setup a missing pack/internet is a
warning, never a failed setup; from the page an install failure is reported as failed. Post-steps: `akmods`, `nvidia-ctk
runtime configure` + CDI spec, render/video groups (admin, `lemonade`), memlock for the NPU, `mokutil --import` with a
one-time password **on stdin**, returned once as `secret`. DOD: offline only unless `allow_online`; signed packs only
unless `allow_unsigned_packs`; every install appended to `/var/lib/quorate/ai-drivers/inventory.json` (S4 evidence).
The page streams installs through `quorate-setup apply --only ai-drivers` with `{"install": source}` (never saved).

## 4. Offline driver packs

Folder `quorate-driver-pack/` (USB, the ISO, `/var/lib/quorate/driver-packs/<id>/`): `quorate-driver-pack.json`
(`schema: quorate-driver-pack/1`, id, base, release, arch, profiles, components, `files[{path,size,sha256,licence?,
origin?}]`), optional `quorate-driver-pack.json.sig` (SHA-384 ECDSA/RSA over the manifest, checked with the system
OpenSSL against `/etc/pki/quorate/pack-keys/*.pem`), `SHA256SUMS`, `rpms/` (createrepo_c), `keys/`, `windows/`,
`worker/`, `LICENSES/` + `NOTICE.txt`. Checks: schema, every file's size and hash, no path outside the folder, strict
(no unlisted files) on every edition and at every install (R1-006); the import copies and checks again. The pack's
`keys/*.asc` never go into the system's RPM keyring (that trusted them for every repository, for good): only the
keys the manifest lists check every listed RPM with `rpmkeys --dbpath <tmp> --define "_keyringpath <tmp>/pubkeys"
--define "_pkgverify_level signature" --checksig` in a keyring that is thrown away, then dnf installs from the pack
alone (`--disablerepo=*`, that repository's `gpgcheck=0` for that one transaction: the signatures were just checked).
A pack without keys keeps `gpgcheck=1` (its RPMs must be signed by a key the system trusts). The AI worker's setup
does the same. Not covered: the RPM files could be swapped on the drive between the check and dnf's read (use the
copy in `/var/lib/quorate/driver-packs/`, which only root can write). S3's AI pack may name a driver pack in `drivers`: call
`ctx.provider("ai-drivers").import_pack(ctx, path)`.

Licences: NVIDIA's driver may be redistributed **unmodified** (NVIDIA licence 2.1.2, Linux exception): left out unless
`--include-nvidia`; the CUDA toolkit is never packed (containers carry CUDA); open kernel modules MIT/GPL; ROCm,
Mesa, XRT, amdxdna open source; linux-firmware redistributable; Lemonade Apache-2.0 (MSI Authenticode-checked on the
PC); nginx for Windows BSD-2-Clause, pinned SHA-256 `ccd0c03f...1151` (1.30.8).

## 5. AI devices: join and serve

* **Codes**: `QJ-XXXXXX-XXXX-XXXX-XXXX-XXXX` (30-bit id + 80-bit secret, Crockford-style alphabet). Only
  SHA-256(id:secret) is stored (`tokens.json`, 0600); single use (marked used under a file lock before signing), expiry
  60 min (DOD 30), five wrong secrets end the code; the same 401 for every bad case; 20 tries/10 min per address.
* **Trust bootstrap**: the setup file carries the gateway CA's PEM and its SHA-256 (DER) fingerprint; the agent
  checks it, then talks to `https://ai-join.<domain>` on the server's LAN address with that name for SNI and the
  check (curl `--resolve` / Python SNI / a marked hosts line on Windows). The Linux one-liner pins the fingerprint.
* **Join**: the device makes its own ECDSA P-256 key and CSR (the key never leaves it); the service (loopback, behind
  the gateway's nginx = system OpenSSL, FIPS on DOD) checks LAN source (DOD: listed networks), OS, FIPS, CSR key type
  (P-256/P-384/RSA 3072+), redeems the code, signs with the **workers' CA** (ECDSA P-384, name-constrained to
  `workers.<domain>` and private IP ranges - checked by test: a public-name cert fails `openssl verify`) a 397-day
  cert `w<id>.workers.<domain>` + IP, serverAuth+clientAuth; returns a bearer token (stored hashed).
* **Serving**: on the device the runtime listens on 127.0.0.1 only; nginx on :8443 requires a client certificate from
  the workers' CA **with CN `router.workers.<domain>`** (mutual TLS; FIPS ciphers/curves in DOD); firewall opened to the
  Quorate's address only. S3's router uses `client_tls()` (`/etc/quorate/ai-devices/{ca,router}.crt|key`), connects to
  `address:port` with SNI/name `server_name`.
* **Health**: heartbeat every 30 s (Windows 60 s) with the bearer token -> `last_seen`, state, models; `renew` 30 days
  before expiry; 410 after removal stops the device (removes its front). Heal reads `last_seen` (no network);
  `worker_status` asks each worker over mTLS (`curl --cert router.crt ... /quorate/health`).
* **Provider for S3**: `ctx.provider("ai-devices").workers(ctx, online_only=True)` -> `[{id, name, server_name, address,
  port, endpoint, os, hardware, runtime{kind, port}, models[], online, last_seen, fips}]`; `client_tls(ctx)`.
* **DOD**: LAN networks list, FIPS mode required (unless allowed), Linux only (Windows: nginx's own OpenSSL is not
  FIPS-validated), worker installs from packs unless allowed.

## 6. Open questions and gaps

* Not run on hardware: Fedora 45 ROCm on gfx1151, EL 10.3's DRM backports, xdna DKMS on EL 10.3, the Windows script
  (no pwsh here: static checks only - ASCII, CRLF, here-strings, braces, read-only variables, pins).
* XRT for Fedora 45 and the amdxdna DKMS RPM for EL 10.3 are rebuilt by `build/driver-pack.sh` (the DKMS build step is
  documented, not automated). Lemonade on Windows installs per user (starts at sign-in), not as a service.
* Worker model assignment (which model a worker loads) is S3's: the vLLM worker waits for `--model`.
* nginx client-certificate checks on the gateway would let heartbeats use mTLS instead of a bearer token (A1).

## 7. Requests

* **S3**: route to `ctx.provider("ai-devices").workers(ctx)` with `client_tls()`; read `ctx.provider("ai-drivers")
  .status(ctx)["runtime"]` (engines, backend, npu); own the runtime pins (`RUNTIMES` in ai_devices.py / the agent);
  call `import_pack()` for an AI pack's `drivers`; tell me if port 8018 clashes; a model-assignment field in the
  heartbeat answer.
* **S6**: GB10 driver + userspace packages in the gb10 fragment (I show them as "from the system"); DGX OS layer path
  `/usr/lib/quorate/python` for the join service unit.
* **A2**: add `ai-drivers` to every edition's fragments; on `--offline`, run `build/driver-pack.sh` for the edition's
  base/arch (or support a `collect` key: packages put in the offline repo but not installed - `x-collect` lists them)
  and put the result on the ISO as `quorate-driver-pack/`; sign packs with a Quorate build key.
* **A1**: the `gpu` module's `nvidia-install` can delegate to `ctx.provider("ai-drivers").install(ctx, "online",
  ["nvidia-driver", "nvidia-container-toolkit"])` (AlmaLinux signed modules); optional client-cert routes in the gateway.
* **S1**: serve `w<id>.workers.<domain>` records from `workers.json` if useful; IPsec subnet for DOD `lan_networks`.
* **S4**: `inventory.json` and the DOD settings as evidence (CM-8, CM-7, SC-8, SC-13).
* **U5**: the wizard can show `status["ai-drivers"].plan` in its hardware step.

## Sources

ROCm 10.2 compatibility matrix https://rocm.docs.amd.com/en/latest/compatibility/compatibility-matrix.html ·
ROCm install (RHEL 10 repo, `amdrocm10.2-gfx1151`) https://rocm.docs.amd.com/en/latest/install/rocm.html ·
Strix Halo memory https://rocm.docs.amd.com/en/latest/how-to/system-optimization/strixhalo.html ·
Fedora HC SIG GPU targets https://fedoraproject.org/wiki/SIGs/HC · rocm-hip versions
https://packages.fedoraproject.org/pkgs/rocclr/rocm-hip/ · gfx1151 runtime fix https://bugzilla.redhat.com/show_bug.cgi?id=2430582 ·
Fedora kernel https://packages.fedoraproject.org/pkgs/kernel/kernel/ · XRT https://packages.fedoraproject.org/pkgs/xrt/xrt/
and https://bugzilla.redhat.com/show_bug.cgi?id=2480195 · xdna-driver https://github.com/amd/xdna-driver ·
Lemonade NPU on Linux https://lemonade-server.ai/flm_npu_linux.html · lemonade-server in Fedora
https://packages.fedoraproject.org/pkgs/lemonade-server/lemonade-server and https://bugzilla.redhat.com/show_bug.cgi?id=2453414 ·
Lemonade releases https://github.com/lemonade-sdk/lemonade/releases · CentOS Stream 10 amdxdna config
https://gitlab.com/redhat/centos-stream/src/kernel/centos-stream-10 (`redhat/configs/rhel/generic/x86/CONFIG_DRM_ACCEL_AMDXDNA`,
from tag kernel-6.12.0-274.el10) · amdnpu in amd-gpu-firmware https://src.fedoraproject.org/rpms/linux-firmware and
https://git.almalinux.org/rpms/linux-firmware/src/branch/c10/linux-firmware.spec · NVIDIA on AlmaLinux
https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/620/almalinux.html and
https://wiki.almalinux.org/documentation/nvidia.html · NVIDIA licence 2.1.2 https://download.nvidia.com/suse/sle15sp5/NVIDIA-LICENSE ·
DGX Spark stack https://docs.nvidia.com/dgx/dgx-spark-porting-guide/latest/porting/software-requirements.html and
https://docs.nvidia.com/dgx/dgx-spark/nvidia-container-runtime-for-docker.html · nginx for Windows https://nginx.org/en/download.html ·
images: Docker Hub `vllm/vllm-openai:v0.34.0` (amd64+arm64), GHCR `ggml-org/llama.cpp:server-*-b12723` (checked 2026-11-26).

## Screenshots

`/opt/quorate-dev/shots/quorate2/ai-drivers/` (24): consumer-dark and dod-dark, desktop and phone - the page, component
details, install running/done, Add an AI device (form, join code + QR), devices with a check. `python3
tests/ui/ai_hardware_shots.py` remakes them (fails on console errors or CSP violations).
