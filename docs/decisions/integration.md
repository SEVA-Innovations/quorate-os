# Integration (I1, wave 3): contracts, fixes, what is still open

Owner: I1. The modules of waves 1 and 2 (14 agents, built in isolation) working together on the real engine. Research
date 26 Nov 2026. Branch `wave3-i1`. Everything here is dry-run tested (blueprint 4: no real machines, no ISO builds).

## 1. Test suite

`python3 -m pytest tests/`: **1116 passed, 14 skipped, 2 failed** at the end of this wave on this branch. The two
failures are U6's (`tests/test_ui_firstrun.py::test_fixtures_match_the_engine`, `tests/test_ui_design_system.py::
test_jsdom_suite`, the same 5 first-run jsdom cases that fail on `main`); U6 fixed them on `wave3-u6`. After merging,
**regenerate the engine-made UI fixtures** (`tests/ui/tools/make-firstrun-fixtures.py`,
`tests/ui/ai_hardware_fixtures.py`, `tests/ui/tools/make-homepage-theme.py`): this branch changes what the engine
reports (the AI runtime report, stacks `items`, updates actions, compliance `fapolicyd`/`blocked`, identity
`controls`, fapolicyd's default).

Tests that encoded an assumption the integrated system no longer holds were changed to the intended rule (never to
let wrong behaviour pass):

| Test | Old assumption | Rule now |
|---|---|---|
| `test_build_editions::test_cli_list_show_and_missing` | some fragment is missing | all exist; the "missing" path is tested on a copy without one |
| `test_apps_module` RomM OIDC, `test_network_remote` Headscale | no identity provider | Accounts is on by default (S2) and applies first: SSO on; the "own sign-in" case is tested with identity off |
| `test_cipher_module` live video, nvidia | A1's plain firewalld, no AI module | S1's firewall module records CIPHER's ports in its LAN zone; with Quorate's AI on, CIPHER's chat uses Ollama (no second vLLM) |
| `test_identity_logins` capture | no cipher module in DOD | the real one says "CIPHER is not installed yet"; the fake replaces it; S5's result shape (`values.account`) |
| `test_offline` aarch64 kickstarts | offline blocks only at the end | compared as a diff: offline-only `%post` blocks may sit before the gb10 block |
| `test_ai_*`, `test_ai_drivers_plan` | drivers decide the runtime from host packages | section 2 |
| `test_compliance_matrix` | one identity module | S2's real one is set aside for the fake |
| `test_layer_install` | CIPHER left alone by default | adopted by default (Jim, 26 Nov); "left alone" is `--keep-cipher-port` |
| `test_compliance_apply` | fapolicyd watch | enforce (Jim, 26 Nov) |

## 2. Who picks the AI runtime (S3 × S7)

**Rule: the drivers report what is possible; the ai module chooses among it; the hardware profile decides only when
there is no drivers report** (no ai-drivers module, or its provider failed).

* `ctx.provider("ai-drivers").runtime(ctx)` (and `status()["runtime"]`) = `ai_drivers.possible_runtime()`:
  `{"scanned", "possible": {vulkan, rocm, cuda, npu}, "after_install", "backends", "npu_drivers", "npu_endpoint",
  "npu_key_secret", "memory_limit_gb", "nvidia": {driver, toolkit}, "host": {vulkan, rocm, lemonade}, "engines",
  "backend", "why"}`. Quorate's model servers are **containers with their own Mesa/ROCm/CUDA**, so what counts is the
  host's part: amdgpu + a render node (Vulkan), + `/dev/kfd` and a kernel that is not too old (ROCm), the NVIDIA driver
  + Docker's NVIDIA runtime or CDI (CUDA), NPU driver/firmware/XRT + a host Lemonade (`lemond` active) for the NPU.
  Host user space (RADV ICD, ROCm RPMs, lemonade-server) is reported apart. The NPU key is a secret's *name*
  (no secret in status). S7's old "Lemonade is not packaged for EL" no longer limits S3: Lemonade is a container.
* S3's `runtimes.normalize_drivers()` reads that report; `_amd_ready`/`_nvidia_ready` use it when present;
  ROCm chosen but not possible → Vulkan with a note; vLLM on Radeon needs ROCm; a pending driver install says
  "the next Apply moves the models to the GPU".
* `AiProvider.chosen(ctx, drivers)` gives S7's AI hardware page what the ai module chose ("AI runs on").
* Tests: `tests/ai_fixtures.drivers_in_place()` makes the fake machine look like one whose drivers are in place
  (Docker's NVIDIA runtime on an NVIDIA box); the "not ready" cases are separate tests.

## 3. Engine changes (A1's area)

* **Providers leave with their module**: a module switched off takes its providers (`ctx.unprovide`); before, an
  identity switched off in the same apply still made apps ask for SSO.
* **`ctx.current_module`** (shared by every view; set by the engine for apply, switch-off, action, upkeep): S1's
  firewall provider records requests under it instead of reading `gateway._owner`.
* **Firewall commit at the end of every apply** (`FirewallProvider.commit`, after the gateway's): stacks installed
  by modules after the firewall (files 55, ai 60, cipher 65, apps 70), also with `--only apps`, get their ports in
  the zone files. Nothing armed (no undo timer).
* **`apply --only` finishes the setup** when every enabled module is applied and OK (`Engine.all_set_up`).
* **Detached apply** (`quorate.detach`): `quorate-setup apply --detach [--only ...]` runs the setup as its own
  systemd unit (`quorate-setup-apply-<time>`, `--collect`) and follows it; `apply --follow [--offset N]` re-attaches
  (lines from N, until DONE/FAILED); the request (it may hold passwords) is a 0600 file the unit reads and deletes
  at once; `status.apply` = `{unit, started_at, only, user, state}`; the dry run runs inline into the same log.
* **Heal leaves containers labelled `com.quorate.heal=<module>` to that module** (CIPHER mid-update); they are not
  counted as "not well" either (their module's health reports them). **`summary.urls`** = every module's
  `public.urls` (U3's desktop places).
* **`when` in schemas** follows the Control Center's `evalWhen` (lists = all, `any`, `not`, list values): S1's
  `{"any": [...]}` was treated as always true by the engine.
* `quorate.controls`: S4's controls row (`control()`, `complete()`, short titles); S1's firewall and remote-access
  rows now carry `title` and `detail`.
* stacks status: each stack has `items: [{name, container, about, icon, route, port, url}]` (U4).
* `updates` actions: `check` (repositories now; pending, reboot needed) and `install` (background unit
  `quorate-updates-install`, security only unless "all"; log `/var/log/quorate/updates-install.log`); status lists
  `actions`, `time`, `checked_at`, `reboot_needed`, `installing`.
* `share` writes S4's two include lines itself when the file services are on (its rewrite dropped them).

## 4. Cross-area requests implemented

| Request | Done |
|---|---|
| ai ↔ ai-devices routing | the router reaches a worker at its LAN address over mutual TLS (`router._WorkerConnection`: SNI and name check `w<id>.workers.<domain>`, router's client certificate); the ai module copies `ca.crt`, `router.crt`, `router.key` (0640) to `/srv/appdata/ai/router/config/workers/` (never the CA key); Heal's look at the AI re-writes the routes when a device joins, leaves or changes models. Tested with real certificates (`tests/test_integration_ai.py`) |
| npu endpoint, memory limit | reported by S7 (section 2); the host Lemonade itself is not installed by anyone yet (gap) |
| CIPHER ↔ AI | `AiProvider.endpoint()`: on a Lemonade machine CIPHER gets Quorate's Lemonade (`http://ai-lemonade:13305`, its key by secret name); CIPHER's AI containers join the `quorate` network through `docker-compose.user.yml`. `ctx.provider("cipher")` with `url()`/`mcp_url()` (None: CIPHER 0.20.1 has no MCP server; the CIPHER analyst agent appears only when it does) |
| logins `capture` ↔ cipher | logins reads S5's `values.account`, passes `username` to `remove_capture_account` |
| `list_devices.owner` = username | owners given as a person's name/email become the username (S2's `KeycloakProvider.people()`, no call-back loop) |
| controls in S4's format | S1 (firewall, remote-access), S2 (3.5.1–3.5.3, 3.5.7–3.5.11, 3.1.1, 3.1.2, 3.1.8, 3.1.11; 3.5.3 from the second-step choice or smart cards) |
| Open WebUI `groups` | claim was there (S2's default scope); Open WebUI now reaches `auth.<domain>` (extra_hosts) and trusts Quorate's CA (bundle) |
| Unix groups | identity makes the 3.8 groups (`groupadd -r`) and keeps people with a Unix account in them (small, additive) |
| A2's fragment items | `ai-drivers` in every edition; `network` stack only from S1's fragment; files images on every offline image |
| notice files on DOD Server | the compliance module carries U3's texts (pinned by S4's test); a noarch `quorate-notices` subpackage from U3's spec would be cleaner (U6) |

## 5. Jim's decisions of 26 Nov (this branch)

* **fapolicyd enforce on DOD** (`_compliance_fapolicyd.py`): `rules.d/35-quorate.rules` lets Docker's runtime
  (dockerd, containerd, shim, runc, docker-init/-proxy) run the containers' programs and anything under
  `/var/lib/docker`, `/var/lib/containerd`; **trade-off**: the images are checked by Quorate's pins and offline
  checksums and isolated by Docker/SELinux, not by fapolicyd. Folders other modules register (CIPHER's
  `<folder>/scripts`) may hold scripts the interpreters run (by path, because CIPHER's own update replaces them while
  it runs; the folder is root's). Quorate's own programs are RPM files (rpmdb trust). Blocked programs come from the
  audit log (`ausearch -m FANOTIFY`, every 2 minutes from Heal) into `status.blocked` / `status.fapolicyd.blocked`
  with `"action": "allow"`; action `allow {path}` trusts that file by SHA-256 (`trust.d/quorate-allowed`; never in
  world-writable folders; logged); `fapolicyd_blocked` reads today's denials now. `watch` stays selectable.
* **GB10 layer adopts CIPHER by default** (`--keep-cipher-port` opts out, `--adopt-cipher` insists); a CIPHER that
  does not answer, or an adoption that rolls back, leaves the rest of the layer installed with a warning. The cipher
  module on the layer manages that CIPHER (no second install).
* **NVIDIA driver on offline media**: `ai-drivers.yaml` `x-driver-pack` (consumer x86_64: amd-halo + nvidia with
  NVIDIA's driver; aarch64: nvidia-gb10; DOD x86_64 without) and `gb10.yaml` `x-gb10-repo` (bundle NVIDIA's userspace);
  the licence (`NVIDIA-LICENSE.txt`) is copied to `/usr/share/licenses/quorate-driver-pack/` and `.../quorate-gb10/`.
  **I2**: make `build/driver-pack.sh --include-nvidia` and `build-gb10.sh --bundle-nvidia` follow these keys.
* S8 (FreeIPA `directory`): identity.py/files.py changes here are small and additive (methods `ensure_unix_groups`,
  `os_groups`, `controls`, `KeycloakProvider.people`).

## 6. Contract check (`tests/test_integration_contracts.py`)

Every module of every edition with the real engine: no broken module; schema fields (types, unique keys, options,
`when` keys and operators, defaults that validate, action fields that name an action); status JSON-safe; the 3.9a
actions of identity, remote-access, vault, logins and cipher with the documented result keys (consumer and DOD,
Keycloak/Vaultwarden fakes, real openssl); route names unique per edition and after a first setup on every edition;
**no host-port collisions** (found one: Crafty's 25500-25600 and the Minecraft server's 25565 → `CRAFTY_PORTS`
25566-25600 while Game servers is on); port blocks; **every image pinned** (exceptions listed: portainer `lts`,
CIPHER's `postgres:16`/`redis:7`); every fragment and stack a fragment names exists; DOD carries no consumer-only
stack or package, offers no consumer module; Tailscale off by default on DOD and not in its packages; **no secret**
(secrets store, stack `.env` secrets, a given password) in setup.json, status, schema, summary.json, routes.json,
oidc-clients.json or the apply output.

## 7. Still open (and why)

* Needs real hardware/machines: Keycloak FIPS strict + a real CAC (S2), the host Lemonade + FastFlowLM for the NPU
  (nobody installs it; S7 reports it when `lemond` runs), ROCm/Vulkan on gfx1151 under EL, worker mTLS with a real
  worker's nginx, fapolicyd enforce on a real AlmaLinux 10 with Docker CE (the rules are fapolicyd's documented
  syntax, not run here: **I2 should boot a DOD image and check `fapolicyd-cli --check-config` and that the stacks
  start**), DKMS builds (akmods/xdna) under enforce, Samba as a domain member.
* I2 (build): BC-FIPS jars folder, `quorate-ai-pack/`, the gb10 repo on aarch64 images, the CIPHER extra-images
  hook, ISO files over 4 GiB (UDF / ISO level 3), the NVIDIA keys above.
* U6: regenerate the UI fixtures after the merge; `quorate-notices` package; the Control Center's use of
  `apply --detach/--follow`, `status.apply`, `blocked` + `allow`, `updates` actions, stacks `items`.
* Not done: the network module on the DGX OS layer (S1's module still assumes NetworkManager/firewalld there);
  Jellyfin's SSO plugin; CIPHER changes for Jim (cipher.md §7: account CLI, capture role, generic OpenAI endpoint,
  MCP search tool); worker model assignment; per-key AI limits.
