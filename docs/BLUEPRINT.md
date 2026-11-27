# Quorate 2.0 "master": the blueprint

Every agent working on Quorate reads this first. It says what we are building, who owns which files, and the
interfaces between the parts, so many people can work at once without breaking each other's work. When this file and
your instructions disagree, your instructions win for your own area; tell the coordinator in your report.

## 1. What Quorate is

Quorate is an installable operating system that turns a machine into a private server (or a workstation that is
also that server): apps, files, identity, remote access, AI agents and, in the DOD editions, CIPHER. It is installed
from a USB stick, then finished in the browser (Cockpit > Quorate, the *Control Center*) by someone who is not a
Linux expert. Quorate 1 (`45.1`, this repository's starting point) is a Fedora 45 remix with Cockpit, Docker CE,
Tailscale, a setup page and the self-hosted app stacks. Quorate 2.0 is the master version: four editions, two bases,
three target machines, CIPHER included.

### 1.1 The four editions

| Edition id | Name | Base | Desktop | What it is |
|---|---|---|---|---|
| `consumer-server` | Quorate Server | Fedora 45 | none (Cockpit in the browser) | Home/small-office server: media (Plex, Jellyfin), library automation, games and game servers, files, private DNS, monitoring, AI agents, people's accounts and devices, Tailscale. **Optional**: the server sets up IP/routing (static IP, DHCP reservations, DNS, VPN egress, even acting as the router) and the firewall. CIPHER optional. |
| `consumer-desktop` | Quorate Desktop | Fedora 45 | KDE Plasma 6, the full custom Quorate look | Everything in Quorate Server, plus the best-looking desktop we can make on the same machine. |
| `dod-server` | Quorate DOD Server | EL (Rocky Linux; AlmaLinux as drop-in), FIPS mode | none | Defense work: CIPHER, AI agent services, file services, identity with CAC-ready accounts, NIST SP 800-171 / CMMC Level 2 hardening. **No** gaming, Plex, streaming or download apps. **Optional**: NIST/CMMC routing and firewall set-up. Offline / air-gap first. |
| `dod-desktop` | Quorate DOD Desktop | EL, FIPS mode | KDE Plasma 6, DOD work look (classification banner, consent banner, smart-card login) | Everything in DOD Server, plus a desktop for DOD work. |

Rules that hold for every edition:

* Nothing is preset: no default passwords, keys or accounts anywhere in the image. Secrets are made on the machine
  at setup (`secrets` module, root-only 0600 under `/etc/quorate/secrets/`), shown once or put in the vault.
* Every feature is a choice in the Control Center with a sensible default; anything that can lock someone out
  (routing, firewall, FIPS) is optional, explained in plain words, and can be undone.
* The setup never formats a disk the person did not choose in the installer or Cockpit > Storage.
* Works offline after install when the offline image was used (no CDNs, no fonts or scripts from the internet; every
  web asset is vendored with its licence).
* Plain US English in the UI. Short sentences. Explain outcomes, not internals.

DOD rules on top:

* FIPS mode from the install (`fips=1`), system crypto policy FIPS, SELinux enforcing, auditd, the consent banner
  (DoD Notice and Consent text) at every login surface. Use only FIPS-approved algorithms in what we add (TLS via the
  system OpenSSL; ECDSA P-256/P-384 or RSA ≥3072; no ChaCha20/Curve25519-only protocols for CUI).
  WireGuard (and so Tailscale) is **not** FIPS-approved: in DOD editions it is off by default and only offered for
  non-CUI administration with that warning; CUI remote access uses IPsec (libreswan) in FIPS mode.
* Never use official DoD/service insignia, seals or logos. "DOD" is just the edition name.
* Classification banner levels are only **UNCLASSIFIED** and **CUI** (see `src/brand/tokens.json`); the UI must say
  Quorate is not accredited for classified information.
* Be honest about compliance: Quorate *helps* meet NIST SP 800-171 / CMMC L2 controls and produces evidence; it does
  not make anyone "CMMC certified". Say which controls are covered by the system and which are the organisation's.

### 1.2 The machines

| Machine | Arch | Notes |
|---|---|---|
| AMD Ryzen AI Max+ 395 ("Strix Halo") | x86_64 | Radeon 8060S (RDNA 3.5, 40 CU, gfx1151), XDNA 2 NPU, unified LPDDR5x up to 128 GB. |
| AMD Ryzen AI Max+ (PRO) 495 ("Gorgon Halo") | x86_64 | Radeon 8065S (RDNA 3.5, 40 CU, higher clocks, gfx1151 family), XDNA 2 NPU, up to 192 GB unified, up to 160 GB usable by the GPU. Same software path as the 395. |
| NVIDIA GB10 (DGX Spark and OEM GB10 boxes) | aarch64 | Ships DGX OS 7 (Ubuntu 24.04). Other distributions need NVIDIA's patched kernel for the GPU and the ConnectX-7 NIC; displays are often not detected. Two paths: **(a) the Quorate layer** installed on top of DGX OS (supported path, nothing wiped) and **(b) an experimental Quorate aarch64 installer** with NVIDIA's kernel. The real GB10 is shared and runs CIPHER today: nothing is ever installed on it by an agent. |

"The agents should be set up from the beginning": the AI agent stack (model server, chat/agent UI, agent services,
CIPHER's AI) is chosen and started by the first setup, tuned to the hardware it finds, with no manual steps.

### 1.3 Easy AI (Jim's requirements, added 25 Nov)

* **vLLM and Lemonade built in**, plus llama.cpp/Ollama where they fit better, chosen per machine automatically
  (Lemonade with ROCm/Vulkan and the XDNA 2 NPU on the AMD Halo boxes; vLLM with ROCm on Halo where it works, vLLM
  with CUDA on the GB10). One OpenAI-compatible endpoint in front of them for apps, agents and CIPHER.
* **AI agents from a USB drive**: plug in a drive with a *Quorate AI pack* (models, agent definitions, optional
  driver packages) and Quorate offers to install it: checks checksums (and signatures when present), copies, registers
  the models with the right runtime, sets up the agents, done. Works fully offline.
* **AI agents from a Hugging Face link**: paste a model (or agent pack) link; Quorate picks the right files for this
  hardware (format and quantisation that fit its memory and runtime), downloads with resume, registers and starts
  it. Gated models use a token kept in the secrets store. DOD editions: links off by default (air gap); USB import
  with checksum verification and an audit record of where every model came from.
* **Automatic hardware scan and drivers, offline and online**: detect GPU/NPU/CPU and install the right drivers and
  runtimes: from the internet when online, or from a driver pack on the offline installer or a USB drive when not
  (ROCm/amdgpu and the XDNA NPU driver/firmware for AMD, NVIDIA driver + container toolkit + CUDA for NVIDIA,
  NVIDIA's stack for the GB10). Show what was found, what is installed and what each choice does.
* **AI-capable devices**: the same scan-and-set-up for other machines you add as AI workers (another Halo box, a
  GB10, a Linux or Windows PC with a GPU): download a setup (or carry it on USB), it scans, installs drivers and a
  runtime, and joins the Quorate so its models are served through the same endpoint.

## 2. Repository layout and ownership

One git repository: `/opt/quorate-dev/quorate-os` (branch `main`). Every agent works in its **own git worktree and
branch** and only edits the paths it owns. The coordinator merges branches between waves.

```
VERSION                         product version (2.0.0)                                   A2
build.sh, build/, kickstart/    the build: --edition, --arch, --offline                   A2
editions/<edition>.yaml         what each edition is made of                              A2
editions/fragments/<area>.yaml  packages/services/stacks/kickstart bits for one area      owner of that area
rpms/                           RPM specs: quorate-release*, quorate-os                   A2 (others add their OWN spec files)
src/brand/                      logo, wordmark, tokens.json                               U1 (baseline: blueprint)
src/quorate/                    the Python package `quorate` (setup engine)               A1
src/quorate/modules/<id>.py     one setup module per file                                 module owner (table below)
src/libexec/                    small executables (quorate-setup, -heal, -fans, -images)  A1
src/stacks/<id>/                compose.yaml + stack.json per app stack                   stack owner (table below)
src/files/                      system files installed by quorate-os                      A1 (others add under their own subfolders only)
src/cockpit/quorate/            the Control Center (Cockpit plugin): shell, ui/, vendor/  U1
src/cockpit/quorate/pages/<id>.js   one page per area                                     page owner (table below)
src/cockpit/branding/           Cockpit login page branding                               U1
src/desktop/consumer/           KDE Plasma look for Quorate Desktop                       U2
src/desktop/dod/                KDE Plasma look + banners + smart card for DOD Desktop    U3
src/boot/                       Plymouth, GRUB, installer (Anaconda) branding, logos pkg  U2
src/layer/                      the Quorate layer for DGX OS (GB10)                       S6
tests/                          test_<area>_*.py, tests/ui/*.js                           each owner, own files only
docs/decisions/<area>.md        each agent's decisions, research and open questions       each owner
```

### 2.1 Agents and areas

| Id | Wave | Half | Area | Modules / stacks / pages owned |
|---|---|---|---|---|
| A1 | 1 | setup | Core engine: module framework, port of Quorate 1, hardware detection, stacks, secrets, gateway (nginx + internal CA), heal, updates | modules `system`, `storage`, `stacks`, `gateway`, `share`, `fans`, `gpu`, `updates` (and a first port of Quorate 1's Tailscale code as `remote-access`, which S1 then owns); `stack.json` for every existing stack (their wave-2 owners then own them); stacks `core`, `monitoring`; no UI pages |
| A2 | 1 | setup | Build: editions, two bases, x86_64 + aarch64, online + offline, release packages, installer kickstarts | `editions/`, `build/`, `kickstart/`, `rpms/quorate-release*`, `rpms/quorate-os.spec`, `VERSION` |
| U1 | 1 | UI | Design system, Control Center shell, setup wizard engine, Cockpit branding | `src/brand/`, `src/cockpit/quorate/` (except `pages/` other than `home`/`wizard`), `src/cockpit/branding/` |
| U2 | 1 | UI | Quorate Desktop look (KDE Plasma 6), boot and installer branding, `quorate-logos` | `src/desktop/consumer/`, `src/boot/`, fragment `desktop-consumer` |
| U3 | 1 | UI | DOD Desktop: Plasma look, classification + consent banners, smart-card (CAC) login, DOD work apps | `src/desktop/dod/`, fragment `desktop-dod` |
| S1 | 2 | setup | Network: IP/routing, firewall, DNS, VPN egress, Tailscale / Headscale, device enrollment | modules `network`, `firewall`, `remote-access`; stacks `network`, `headscale`; pages `network`, `devices` |
| S2 | 2 | setup | Identity: one login per person (SSO), groups/roles, OIDC for every app, device admin vault, service/kiosk logins | modules `identity`, `vault`, `logins`; stacks `identity`, `vault`; pages `people`, `vault`, `logins` |
| S3 | 2 | setup | AI on the Quorate machine (1.3): runtimes (Lemonade, vLLM, llama.cpp/Ollama), one endpoint, agents from first boot, AI packs from USB and Hugging Face links, model catalogue | modules `ai`, `ai-models`; stacks `ai`; page `ai` |
| S7 | 2 | setup | AI drivers and devices (1.3): hardware scan → drivers/runtimes online or from offline driver packs, AI worker devices (Linux/Windows setup, join, health) | modules `ai-drivers`, `ai-devices`; `src/ai-worker/`; fragment `ai-drivers` (driver packs on the offline image) |
| S4 | 2 | setup | DOD compliance (FIPS, SCAP CUI profile, audit, USBGuard, AIDE, banners, evidence) + file services | modules `compliance`, `files`; stacks `files`; page `compliance`, `files` |
| S5 | 2 | setup | CIPHER inside Quorate (DOD default, consumer optional), media/games stacks for consumer | module `cipher`, `apps`; stacks `media`, `arr`, `games`, `game-servers`; page `apps` |
| S6 | 2 | setup | GB10: Quorate layer on DGX OS + experimental aarch64 installer | `src/layer/`, `build/aarch64/` (with A2's interfaces) |
| U4 | 2 | UI | Home dashboard, app launcher, system/storage pages, Homepage theme, notifications, mobile layout | pages `home`, `system`, `storage`; `src/stacks/core/homepage-theme/` |
| U5 | 2 | UI | First-run wizard experience end to end: presets, hardware discovery, people and device steps (QR), DOD notice/classification step, finish | page `wizard` (and new `ui/` files it needs) |
| I1 | 3 | setup | Integration: merge, build every ISO, boot and install tests, fixes | everything, by agreement |
| U6 | 3 | UI | Visual QA: screenshots of every page, desktop and boot screen; polish | everything visual, by agreement |
| R1 | 4 | — | Independent review | read-only + report |
| H1 | 4 | setup | Hardware support and the installer environment: USB4/Thunderbolt authorization (system, initramfs, installers), no sleep in the installer and on servers, the AMD APU USB-after-sleep fix, the hardware report, firmware and display packages | module `hardware`; `rpms/quorate-hardware.spec`, `src/hardware/`, fragment `hardware`, `build/hardware-updates.sh`, `docs/decisions/hardware.md` |

## 3. Interfaces

### 3.1 Edition and base on the installed system

* `/etc/quorate/edition` - one line: the edition id. Also `VARIANT_ID=<edition>` in `/etc/os-release`.
* `quorate.platform` (A1) gives: `edition`, `base` (`fedora` | `el` | `ubuntu-layer`), `arch`, `is_desktop`,
  `is_dod`, `hardware` (3.6).

### 3.2 Setup modules (`src/quorate/modules/<id>.py`)

Python ≥ 3.9 compatible (EL may be on 3.9 or 3.12; Fedora 45 is 3.14): `from __future__ import annotations`, no
`match`, standard library only at runtime (no PyYAML on the target; JSON for runtime metadata).

```python
from quorate.module import Module, SetupError

class Network(Module):
    id = "network"                     # = file name, unique
    title = "Network"
    order = 35                         # apply order (system 10, storage 20, gateway 30, network 35, firewall 36,
                                       #  identity 40, vault 45, logins 46, remote-access 50, files 55, ai 60,
                                       #  cipher 65, apps 70, compliance 80, updates 90)
    editions = {"consumer-server", "consumer-desktop", "dod-server", "dod-desktop"}
    requires = ("gateway",)            # applied first if chosen
    optional = True                    # the person can leave this module off
    default_enabled = False

    def schema(self, ctx) -> dict: ...                 # the form (3.3)
    def status(self, ctx) -> dict: ...                 # JSON-safe, never secrets
    def apply(self, ctx, choices: dict) -> None: ...   # idempotent; ctx.say("» ..."); raise SetupError("plain words")
    def actions(self) -> dict: return {}               # {"name": callable(ctx, payload) -> dict}
```

`ctx` (A1, `quorate.context.Context`): `edition`, `base`, `arch`, `hardware`, `say()`, `warn()`, `run()`,
`write_file()` (keeps `<file>.quorate-<time>.bak`), `secrets.get_or_create(name, nbytes=24)`, `config` (this module's
saved choices), `stacks` (install/up/down a stack with env), `gateway.add_route(host, upstream, **opts)`,
`fqdn(host)`, `firewall.allow(service_or_port, zone=None)`, `identity.oidc_client(client_id, redirect_uris)`
(interface defined by A1 as a registry; implemented by S2's module), and `dry_run` / `root` for tests (a fake runner
that records commands and a temporary root folder). Modules must work under `dry_run` so tests need no root.

### 3.3 The schema the wizard renders (U1 renders, modules declare)

```json
{"id": "network", "title": "Network", "summary": "One sentence on what this sets up.",
 "optional": true, "default_enabled": false, "group": "Connect",
 "fields": [
   {"key": "mode", "type": "select", "label": "How this server joins your network", "default": "dhcp",
    "options": [{"value": "dhcp", "label": "Automatic (DHCP)"}, {"value": "static", "label": "Fixed address"}],
    "help": "Short help."},
   {"key": "address", "type": "cidr", "label": "Address", "when": {"key": "mode", "equals": "static"}, "required": true}
 ]}
```

Field types: `toggle`, `text`, `password` (never echoed back by `status`), `number`, `select`, `multiselect`,
`ip`, `cidr`, `hostname`, `email`, `list` (of text), `table` (rows of sub-fields: `columns`), `info` (text only),
`warning`, `qr` (value to show as a QR code), `action` (a button that runs `actions()[name]`), `secret_reveal`
(shows a generated secret once). `when` supports `equals`, `in`, `truthy`. Groups shown by the wizard in this order:
`Basics`, `Storage`, `Connect`, `People`, `Apps`, `AI`, `Security`, `Advanced`.

### 3.4 The command the Control Center calls (A1)

All root work goes through `/usr/libexec/quorate/quorate-setup` via `cockpit.spawn(..., {superuser: "require"})`.
Secrets only on stdin, never on the command line.

* `quorate-setup status` → `{"version", "edition", "base", "arch", "hardware", "done", "modules": {id: status}}`
* `quorate-setup schema` → `{"modules": [schema, ...]}` for this edition only
* `quorate-setup apply [--only id,id] < {"user": "...", "modules": {id: choices}}` → streamed lines:
  `» step`, `! problem`, `· detail`, last line `DONE` or `FAILED`
* `quorate-setup action <module> <name> < payload.json` → one JSON object
* Quorate 1 commands keep working (`tailscale-login`, `nvidia-install`, `stack up|down NAME`).

### 3.5 Stacks (`src/stacks/<id>/compose.yaml` + `stack.json`)

```json
{"id": "media", "title": "Media", "about": "Plex, Jellyfin, ...", "group": "Media",
 "editions": ["consumer-server", "consumer-desktop"], "default": true, "required": false,
 "arch": ["x86_64", "aarch64"], "gpu": "optional",
 "services": [{"name": "Jellyfin", "container": "jellyfin", "port": 8096, "scheme": "http", "path": "",
               "about": "Second media server", "route": "jellyfin", "icon": "jellyfin",
               "oidc": {"client": "jellyfin", "redirect": ["/sso/OID/redirect/quorate"]}}]}
```

* Every stack joins the external Docker network `quorate` (A1 creates it) so the gateway can reach it.
* New services publish **no** host ports unless the protocol needs the LAN (DNS 53, SMB 445, Plex 32400, game
  ports, IPsec 500/4500, DERP/STUN 3478); otherwise they bind `127.0.0.1` from their block or no port at all.
* Host port blocks: existing Quorate 1 ports stay; gateway 80/443; Cockpit 9090; CIPHER 8190-8199 (loopback);
  AI 8000-8019 and 11434; identity 8950-8999; network/remote access 8700-8749; files/compliance 8750-8799;
  UI/dashboard 8900-8949.
* Images are pinned to a tag (not `latest`) in new stacks; the offline build collects them per edition and arch.

### 3.6 Hardware profile (A1, `quorate.hardware`)

`{"profile": "amd-halo" | "nvidia-gb10" | "nvidia" | "amd" | "cpu", "cpu_model", "gpus": [...], "gfx": "gfx1151",
"npu": true, "memory_gb", "unified_memory": true, "gpu_memory_gb", "machine": "Ryzen AI Max+ 395" | ...}`.
Detection must not need the network or root where avoidable; tests feed it sample `/proc`, `/sys` and `lspci` text.

### 3.7 Gateway, names and certificates (A1)

* Host **nginx** (from the base OS, so DOD uses the system OpenSSL in FIPS mode) on 80/443, one server block per route.
* Domain: consumer default `quorate.home.arpa`, DOD default `quorate.internal`; the person can set their own. App
  `<route>.<domain>`; the Control Center stays at `https://<server>:9090`.
* An internal certificate authority made at setup with openssl (ECDSA P-384 root, leaf P-256), root cert served at
  `http://<server>/quorate-ca.crt` and shown as a QR code for phones/laptops (device enrolment, S1/U5).
* Routes are written to `/etc/quorate/routes.json`; the DNS part of S1 serves a record for each.

### 3.8 Identity hooks (A1 defines, S2 implements)

`ctx.identity.oidc_client()` and the `oidc` key in `stack.json` are the only ways apps get SSO, so S2 can wire every
app in one place. Groups every edition has: `quorate-admins`, `quorate-users`; consumer adds `media`, `family`,
`guests`; DOD adds `cipher-operators`, `cipher-analysts`, `cui-users`, `auditors`.

### 3.8a Install paths, packaging, the public summary

* The `quorate` Python package installs to `/usr/lib/quorate/python/quorate/`; executables in
  `/usr/libexec/quorate/` add that folder to `sys.path`. Stacks: `/usr/share/quorate/stacks/<id>/`. Control
  Center: `/usr/share/cockpit/quorate/`. Cockpit branding: `/usr/share/cockpit/branding/quorate*/`.
* Each area may ship its own RPM: `rpms/<name>.spec` whose **first line** is
  `# quorate-source: <path>[,<path>...]` (paths relative to the repo root). The build tars those paths into
  `SOURCES/<name>-src.tar` and builds every spec in `rpms/`; specs unpack with `%setup -q -c -T` and
  `tar -xf %{SOURCE0}` as `quorate-os.spec` does. Specs must build on both bases (`%if 0%{?rhel}` where needed).
* `/run/quorate/summary.json` (0644, written by Quorate Heal, A1): non-secret state any user may read: edition,
  hostname, domain, overall health, per-service health, updates pending, AI model state, classification level.
  Desktop widgets (U2, U3) and the login screen read this; never the root-only CLI.
* `os-release`: `ID=quorate`, `ID_LIKE` = `fedora` or `rhel centos fedora`, `VARIANT_ID=<edition>` (A2).

### 3.9 Edition fragments (`editions/fragments/<area>.yaml`, A2 defines the schema)

```yaml
area: identity
editions: [consumer-server, consumer-desktop, dod-server, dod-desktop]
packages: {common: [nginx, openssl], fedora: [], el: []}
exclude: {common: [], fedora: [], el: []}
services_enable: []
firewall_services: [https]
stacks: [identity]            # their images go on the offline image
kickstart_post: ""            # optional, runs in %post (chroot)
boot_args: {dod: ["fips=1"]}  # optional
```

`editions/<edition>.yaml` lists the fragments, base, desktop and defaults. A2 merges them into the kickstart.

### 3.9a Action contracts shared by wave 2 (people, devices, vault, logins)

`quorate-setup action <module> <name> < payload.json` returns one JSON object using the Control Center's result keys
(`message`, `url`, `qr`, `secret`, `values`; see `docs/decisions/ui-design-system.md`). Secrets appear once, in
`secret`, and are never in `status` or `list_*` results.

| Module | Action | Payload | Result |
|---|---|---|---|
| `identity` | `list_people` | `{}` | `values.people: [{username, name, email, groups: [], devices: n, state: active\|invited\|disabled}]` |
| `identity` | `add_person` | `{username, name, email, groups: []}` | `message`, and `secret` (one-time password) or `url` + `qr` (invite link); `values.person` |
| `identity` | `reset_person` | `{username}` | as `add_person` |
| `identity` | `set_groups` | `{username, groups: []}` | `message` |
| `identity` | `remove_person` | `{username}` | `message` |
| `remote-access` | `list_devices` | `{}` | `values.devices: [{id, name, owner, kind: phone\|laptop\|tv\|server\|other, address, online, last_seen, via: tailscale\|headscale\|ipsec\|lan}]` |
| `remote-access` | `enroll_device` | `{owner, name, kind}` | `message`, `qr`, `url`, `values.expires_at` |
| `remote-access` | `remove_device` | `{id}` | `message` |
| `vault` | `list_device_credentials` | `{}` | `values.credentials: [{id, name, kind, address, username, updated_at}]` |
| `vault` | `add_device_credential` | `{name, kind: router\|camera\|switch\|printer\|nas\|other, address, username}` | `message`, `secret` |
| `logins` | `list_logins` | `{}` | `values.logins: [{id, name, kind: tv\|kiosk\|capture\|service, apps: [], created_at}]` |
| `logins` | `add_login` | `{name, kind, apps: []}` | `message`, `secret` and/or `url` + `qr` |
| `logins` | `remove_login` | `{id}` | `message` |
| `cipher` | `add_capture_account` | `{name}` (called by `logins` for kind `capture`) | `message`, `secret` |

Base for the DOD editions: **AlmaLinux 10** for both (Jim, 25 Nov: Plasma 6, newer kernel for the AI Max
GPU/NPU; FIPS mode on; AlmaLinux 10's modules are not FIPS 140-3 certified yet, so 800-171 3.13.11 is documented as a
gap until they are). AlmaLinux 9 (certified path: frozen 9.6 + TuxCare) stays a one-line switch in
`editions/bases.yaml` (`el.major`). Write EL code for 10 first; keep 9 working where it costs little.

### 3.10 Look and feel

`src/brand/tokens.json` is the single source of colors, fonts, radii, spacing and motion for every surface: the
Control Center, the Cockpit login, the Homepage dashboard, KDE Plasma (color schemes), SDDM, Plymouth, GRUB and the
installer. Consumer: *Quorate Night* (dark, violet→cyan gradient, glass surfaces). DOD: *Quorate Field* (dark,
sober steel blue and olive, flat, high contrast). Marks: `quorate-mark.svg` (gradient) and `quorate-mark-dod.svg`.
Fonts: Inter (UI) and JetBrains Mono, both SIL OFL; fall back to Noto where a package is missing.

Control Center tech: no build step. Vendored ES modules (Preact + hooks + htm, MIT) in `src/cockpit/quorate/vendor/`
with their licences; components in `ui/`; pages in `pages/<id>.js` exporting
`{id, title, icon, order, editions, group, Page}`. Everything works without internet.

## 4. How every agent works

1. Read this blueprint, then the code you build on. Write your decisions and research to `docs/decisions/<area>.md`.
2. Work only in your git worktree; edit only what you own (section 2). Need something from another area? Put it in
   your report under **Requests for other areas**; if it blocks you, add the smallest shim inside your own files.
3. Commit on your branch when done (and at milestones). The repository's git identity is already set. Plain commit
   messages: **no** co-author, session or any other trailer. Never push. No remotes.
4. Tests: `python3 -m pytest tests/` (your tests plus the existing ones must pass). UI: Node 22 with jsdom
   (`npm install` inside a scratch folder outside the repo is fine) and screenshots with Python Playwright using
   `/usr/bin/google-chrome` (`p.chromium.launch(executable_path="/usr/bin/google-chrome")`). Put screenshots in
   `/opt/quorate-dev/shots/quorate2/<area>/` (not in the repo).
5. Resources are small (2 CPUs, 7 GB RAM, ~13 GB free disk, no KVM). Only A2 and I1 build ISOs, one at a time, with
   `QUORATE_OUT=/opt/quorate-dev/quorate-os/out`. Others: no ISO builds, no image pulls over 1 GB, at most 3 GB
   scratch, clean it up.
6. Safety: do not touch any real machine (no SSH, no Tailscale sign-in, no remote-device tools, nothing on the
   GB10, the Quorate server or anyone's PC). Do not create external accounts or publish anything. Do not modify
   `/opt/quorate-dev/cipher` (read it; copy what you need). No credentials, keys, passwords or personal data in the
   repository. Third-party code and assets only with a licence that allows redistribution; record it.
7. Report back in ≤ 400 words: what you built, files, decisions, tests run and results, known gaps, requests for
   other areas.

## 5. Jim's decisions log

* 25 Nov: editions, bases (Fedora consumer / Rocky-Alma DOD), KDE Plasma for both desktops, GB10 both paths, all four
  kinds of logins; easy AI (1.3); DOD on AlmaLinux 10 for both editions.
* 26 Nov:
  * **fapolicyd (application allow-list) ships in `enforce` on DOD** — tested so Quorate's own apps and containers
    still run; anything blocked shows in the Control Center with a one-click allow; `watch` stays available.
  * **FreeIPA**: add it (new `directory` area): join an existing FreeIPA domain (and AD through realmd/sssd if it costs
    little), or host a FreeIPA server on the Quorate machine; Keycloak federates it; DOD desktops and smart cards use
    it through sssd; Samba runs in FIPS mode as a domain member when joined.
  * **CIPHER on both**: on the GB10 the Quorate layer takes over the existing CIPHER by default (backup + automatic
    rollback; opt-out flag), and CIPHER stays part of Quorate. Nothing is installed on the real GB10 until Jim says so.
  * **NVIDIA driver on offline media**: ship NVIDIA's driver unmodified with its licence on the offline images and
    driver packs (consumer x86_64 NVIDIA and GB10 aarch64), licence text alongside.
- 26 Nov: updates without a reinstall, and dnf directed to GitHub from now on: the `packages` branch of this repository carries each release's built packages; `quorate-update` (daily check, `sudo quorate-update`, `--from media` for a stick) - docs/decisions/updates.md.
