# Release testing: the ISOs, booting them, and Quorate running for real (I2, wave 3)

Owner: I2 (wave 3: builds, ISOs and live tests). Date: 26 Nov 2026. Build host: 2 CPUs, 8 GB RAM, ~15 GB free disk,
no KVM, cgroup v1, a kernel booted with `ipv6.disable=1`. Screenshots are not in the repository:
`/opt/quorate-dev/shots/quorate2/iso/` (QEMU) and `/opt/quorate-dev/shots/quorate2/live/<base>/` (Cockpit and the
Control Center).

## 1. What "tested" means here

| Level | How | What it proves |
|---|---|---|
| Packages | every spec in `rpms/` built on each base by `build/inside.sh` (Fedora 45, AlmaLinux 10.3), `dnf builddep` first, then `rpmlint` (errors fail the build; `build/rpmlint.toml` filters only dictionary words) | the RPMs build and are lint-clean on both bases |
| Package set | the edition's whole kickstart package list resolved with dnf against the real repositories | the installer will find everything |
| ISO | lorax (own installer per edition, with `quorate-release-<edition>` and the logos package in it) + mkksiso | a bootable image with the kickstart and the Quorate repository |
| Boot | `tests/live/boot_iso.py`: QEMU TCG, UEFI (OVMF), `-cpu max`; screenshots of the boot menu and the installer | the image boots, names itself Quorate, the installer comes up with the Quorate look |
| Live system | `tests/live/run.sh`: the edition's packages installed from the build's repository into a systemd container of the base, then Quorate Setup (`status`, `schema`, a real `apply`), then Python Playwright + Chrome through the real Cockpit login and the Control Center | the installed software works together: Cockpit, superuser, quorate-setup, nginx, firewalld, the pages against the real backend |

## 2. The live test (`tests/live/run.sh`, opt-in)

`tests/live/run.sh [fedora|el|all] [--keep] [--reuse] [--no-apply] [--no-browser]`. Not part of `pytest tests/`
(it needs Docker, the build's repository, Chrome, and ~10 minutes per base).

* **Image** (`tests/live/Containerfile`): the base image, the edition's plan (`build/editions.py plan`) for package
  list, excludes and repositories, the Quorate repository from `$QUORATE_OUT/repos/<base>-x86_64/quorate-repo`
  (`docker build --build-context repo=...`). Groups (`@core`, `@standard`), kernel headers and firmware are left out
  (a container boots no kernel). The image's own release packages are removed first (`rpm -e --nodeps`): the build's
  excludes (`fedora-release*`, `almalinux-release` ...) stop dnf from swapping them itself; a fresh install never has
  them.
* **systemd without `--privileged`.** The host has cgroup v1 only and systemd 258 no longer starts there.
  `tests/live/live-init` (PID 1) mounts cgroup2 over `/sys/fs/cgroup`, moves itself into a cgroup of its own and
  enters a new cgroup namespace, then execs `/sbin/init`. The Quorate packages come from the base's
  `all-rpms/` (everything the last build made); the plan decides what is installed. The container gets `CAP_SYS_ADMIN` (that mount),
  `CAP_NET_ADMIN`/`NET_RAW` (firewalld in its own network namespace), audit and ptrace capabilities, nothing else: it
  sees no host disk (`/dev` is Docker's minimal one) and cannot change the host kernel's settings (`/proc/sys` stays
  read-only). Quorate's own `sysctl.d` (`kernel.panic_on_oops=1`, ...) and `modprobe softdog` in first boot would
  otherwise reach the build host from a privileged container. Consequence: no Docker inside, so the modules that run
  stacks are applied in a dry run or not at all (below).
* **What the installer's `%post` does** is repeated (`/etc/quorate/edition`); a throwaway account `quorate-test` with
  a random password (kept in memory only, `wheel`) is made; Cockpit's socket is started.
* **Quorate Setup**: `status` and `schema` saved as JSON; then a real `apply --only` of the modules that need no
  Docker (`tests/live/choices.py`): consumer `system, gateway, network (names only; AdGuard needs Docker), firewall`;
  DOD `system, gateway, network (unbound DNS), firewall (nist), compliance`. `identity` is applied with `--dry-run`
  (its Keycloak stack needs Docker).
* **Browser** (`tests/live/drive.py`): Cockpit's login page (screenshot: the Quorate login branding), sign-in,
  *Limited access* -> administrative access with the password, then `#/home`, `#/wizard`, every `#/wizard/<module>`,
  the whole "Get started -> Continue ... -> Review" walk, and every other page. Each page: a screenshot, its `h1`,
  the error notices it shows; all console messages of all frames, uncaught errors, failed requests, HTTP errors, and
  CSP violations (an init script reports every `securitypolicyviolation`). `report.json` per base.

## 3. Results (26 Nov 2026)

### ISOs (`$QUORATE_OUT` = `/opt/quorate-dev/quorate-os/out`)

Jim uses only the Master; the next wave rebuilds everything. Only `Quorate-2.0-Master-x86_64-r4.iso` is kept in
`out/` (with the consumer-server and dod-server installer caches and `repos/`); the other images below were deleted
for disk space after they were checked.

| Image | Size | sha256 | Notes |
|---|---|---|---|
| `Quorate-2.0-consumer-server-x86_64.iso` (19:15) | 1.3 GB | `ade9530ee117…` | own Fedora 45 installer (lorax of 15:00, `--reuse-lorax`), RPMs from main 888f2ae; repository: 8 Quorate packages (R1-012) |
| `Quorate-2.0-consumer-desktop-x86_64.iso` (19:41) | 1.3 GB | `0fe0a9a1828a…` | own Fedora 45 installer (new lorax), main c3c9718; installer os-release "Quorate Desktop 2.0 (a Fedora Remix)", `VARIANT_ID=consumer-desktop`; repository: 9 packages |
| `Quorate-2.0-dod-server-x86_64.iso` (19:21) | 879 MB | `a7e63aa851f9…` | own AlmaLinux 10.3 installer (lorax of 16:00), `fips=1`, main c3c9718; repository: 10 packages (CIPHER package without a kit, as the edition names it) |
| `Quorate-2.0-dod-desktop-x86_64.iso` (19:18) | 883 MB | `e277a1d24de8…` | own AlmaLinux 10.3 installer (lorax of 17:50), `fips=1`, main c3c9718; installer os-release "Quorate DOD Desktop 2.0"; repository: 11 packages |
| `Quorate-2.0-Master-x86_64.iso` (16:27), `-r2` (17:00) | 2.2 GB | `c00ae31c08fb…`, `5baec842dec9…` | first Master (**DOD entries stop at the FIPS check**, see 3.4) and its fix; superseded, deleted from `out/` (both on Jim's PC) |
| `Quorate-2.0-Master-x86_64-r3.iso` (17:46) | 2.2 GB | `adb5c108ed6e…` | r2's layout with the DOD Desktop package fixes, Fedora RPMs from the merged code (17:17), no CIPHER package; on Jim's PC |
| `Quorate-2.0-Master-x86_64-r4.iso` (18:27) | 2.3 GB | `695b51f8920a…` | main 888f2ae (F1's review fixes) merged, both bases' RPMs rebuilt from it; R1-012 build side: each base's repository only what its two editions name and need (Fedora 10 packages, EL 11), no CIPHER; the one to use |

Every spec builds on Fedora 45 and AlmaLinux 10.3 and rpmlint reports **0 errors** on both (868/924 warnings, mostly
`no-documentation`, `dangling-symlink` for the Papirus links and `hidden-file-or-dir`).

What the installers say about themselves (read from their `install.img`, `tests/live` + xorriso/unsquashfs):
consumer: `.buildstamp` Product "Quorate OS" 2.0, os-release `PRETTY_NAME="Quorate Server 2.0 (a Fedora Remix)"`,
`LOGO=quorate`, Anaconda profiles `quorate-consumer-server/-desktop` (base `fedora-server`/`fedora-kde`,
`custom_stylesheet=/usr/share/anaconda/pixmaps/quorate.css`), Quorate's `webui.css`, `quorate.css`, sidebar logo.
DOD: `PRETTY_NAME="Quorate DOD Server 2.0"`, profiles based on `almalinux` with the Quorate stylesheet, the DOD
artwork (quorate-logos-dod). Boot menus: "Install Quorate OS 2.0" (no "45" any more), "Test this media & install",
Troubleshooting; DOD adds "... in FIPS mode" and `fips=1` on every entry.

### 3.1 Booting the ISOs in QEMU (TCG, OVMF)

* **consumer-server**: GRUB menu (`iso/consumer-server-bootmenu.png`), kernel, `Anaconda 45.30 for Quorate OS 2.0
  started`, the kickstart is read. With `-cpu max` the graphical session crashed (`run-in-new-session exited on
  signal 11`, `iso/cpu-max-run/`): a TCG/llvmpipe problem of that CPU model, not of the image; with `-cpu qemu64` it
  got to the graphical session but TCG on 2 shared CPUs did not finish drawing the web installer within 40 minutes.
* The DOD installer is checked through the Master (3.4): FIPS mode on, Anaconda 40.22 for Quorate OS 2.0, GTK session.
* Cosmetic (fixed): the installers were started with `rhgb`; their initrd has no Quorate splash, so Plymouth drew
  rows of `#` for a minute. Installer entries no longer get `rhgb` (the installed system keeps `rhgb quiet`).

### 3.2 Live system, Fedora 45 (Quorate Server)

Image from the plan + the build's repository; systemd up ("degraded": auditd, tailscaled, nginx before the gateway
fix - container limits). `quorate-setup status` / `schema` OK (21 modules, none broken). Real apply of `system,
gateway, network (names), firewall`: **DONE** (after the gateway IPv6 fix). Identity in a dry run: stops at "Quorate
does not know the administrator account yet" (the dry root has no account: expected). Cockpit login page shows the
Quorate Night branding (`live/fedora/00-cockpit-login.png`); sign-in, administrative access, then Home, Setup, every
setup step (21), the whole Get started -> Review walk (10 screens) and 12 pages: **all render, 0 CSP violations,
0 JavaScript errors** (only Cockpit's own pre-login 401 and a crypto-policy warning of its Overview page).
Screenshots: `live/fedora/*.png`, `report.json`. Rerun at 17:25 with the merged code (I1's merge, RPMs rebuilt
17:17): image, `status`/`schema`, the same apply (**DONE**: certificate authority, `*.quorate.home.arpa`
certificate, firewall zone `quorate-lan`, nginx IPv4-only notice) and the whole walk again **clean** (0 CSP
violations, 0 JavaScript errors, no page showing an error, none left blank). Again at 19:06 on the review fixes
(main 888f2ae, the RPMs of Master r4): apply **DONE**, `passwd` (PAM) after it in under a second, the walk clean
(only Cockpit's pre-login 401 and its crypto-policy warning).

### 3.3 Live system, AlmaLinux 10 (Quorate DOD Server)

Same approach. Real apply of `system, gateway, network (unbound DNS), firewall (nist), compliance`: **DONE**, with
honest warnings (FIPS off and SELinux disabled in a container; USBGuard has no USB; "Keep the new firewall settings"
countdown). The Cockpit login page: CUI strips top and bottom, the CUI notice, Quorate Field look
(`live/el/00-cockpit-login.png`). Findings, not fixed here (others' areas or the sandbox):

* **Administrative access crashed Cockpit's bridge** at first: "Problem becoming administrator: Server has closed the
  connection", journal `OSError: sd_bus_attach_event: Invalid argument` in cockpit-bridge's D-Bus channel, then
  `CockpitProtocolError: channel is already open`. Cause: the `almalinux:10` container image masks
  `systemd-logind` (Fedora's does not), and Cockpit 366 does not survive the failed login1 activation. Not a Quorate
  bug and not possible on an installed system (logind always runs); the test image now unmasks logind
  (`tests/live/Containerfile`). With logind: administrative access works, and the DOD walk is **clean**: the consent
  gate (acknowledged), Home, Setup, all 20 setup steps, the Get started -> Review walk (10 screens) and 12 pages
  including Compliance render with **0 CSP violations and 0 JavaScript errors**; the Compliance page reports the
  container's real state (FIPS off, SELinux disabled, auditd not running, 18 of 110 met / 22 partial / 38
  organisation / 32 not met). Screenshots `live/el/*.png`, `report.json`. (UI wording: "Your organisation's" is
  British spelling - U6.)
* **Rerun on the review fixes** (18:53, main 888f2ae, the RPMs of Master r4): real apply of the same modules
  **DONE** (sign-in rules: 3 tries, 15+ characters, 5 remembered; fapolicyd enforce; DISA STIG baseline); then
  **`passwd` (PAM) for a second throwaway account: "password updated successfully" in under a second** (no hang;
  `live/el/passwd.txt`); the walk again (consent, Home, Setup, 21 steps, Get started -> Review, 12 pages): 0 CSP
  violations, no page showing an error or left blank. New since U6's merge: every page logs a console error and a
  failed request for `/cockpit/static/anaconda-branding.css` (the `@import` that `branding.css` gained for the web
  installer finds no file on an installed system: Cockpit answers 404 as text/html). Harmless to the look, but not
  "inert" as its comment says. Fixed on main (c3c9718: the DOD branding no longer imports it); the last rerun
  (19:45, main c3c9718 merged) logs only Cockpit's pre-login 401, and `passwd` after the apply again took under a
  second.
* **`chpasswd` without `-c/-s` burns minutes of CPU after the compliance apply** (killed after 60-100 s; with
  `-c SHA512 -s 100000` it takes 0.08 s). Not the `SHA_CRYPT_*_ROUNDS` keys (tried 5000, MIN+MAX). Quorate's own
  account code should be checked for the same path (S2/S4).
* **fapolicyd** (enforce since I1's merge): the rules compile (`fagenrules`: 22 rules) and `fapolicyd-cli
  --check-config` is OK, but the daemon cannot start in this sandbox's containers ("Cannot change to uid 993": it
  needs CAP_SYS_RESOURCE, which Docker here refuses), so enforce mode with Quorate's programs and Docker was **not**
  exercised. Quorate's programs ran (without fapolicyd). Docker CE 29.10.1 itself starts inside the container
  (cgroup v2, bridge network); running a container needs `/var/lib/containerd` on a volume too (fixed in run.sh, not
  rerun).

### 3.4 Quorate Master (x86_64)

`build/master.sh` (`./build.sh --master [--arch] [--with-cipher]`, `QUORATE_MASTER_SUFFIX`): Fedora's boot loader
(shim + GRUB, BIOS and UEFI), both installers, both Quorate repositories, the four kickstarts (`/ks/<edition>.ks`,
Quorate repository path per base), updates images that give the Desktop entries their identity, the Quorate GRUB
theme (generated Inter font), entries for the four editions (DOD with `fips=1`) and Test options (basic graphics and
text install per edition, check the medium, rescue Fedora/EL, firmware settings).

* First build (16:27): menu OK; Fedora entry OK (stage2 and kickstart found by label, os-release Quorate Server,
  `/run/install/repo` is the whole stick so the repository path resolves). **DOD entries reset ~2 minutes in**:
  in FIPS mode the EL installer's initrd (dracut `fips.sh`, line 181) checks `/run/install/repo/images/pxeboot/vmlinuz`
  against the HMAC in its install.img, and on that layout that path was Fedora's kernel.
* r2 (17:00): AlmaLinux installer at the root, Fedora's under `/fedora`. DOD Server entry: FIPS check passes,
  `fips_enabled=1`, os-release "Quorate DOD Server 2.0", `inst.ks=.../ks/dod-server.ks`, Anaconda 40.22 started,
  GTK session up (`master/r2-dod-server-*.png`).
* r3 (17:46): r2 plus the DOD Desktop fixes (section 4) and the merged code's Fedora RPMs; CIPHER left out. The
  "Install Quorate DOD Desktop 2.0 · FIPS" entry: AlmaLinux kernel, FIPS check passed, Anaconda started; its shell
  shows `inst.ks=.../ks/dod-desktop.ks inst.updates=.../updates/dod-desktop.img fips=1`, `fips_enabled=1`,
  os-release "Quorate DOD Desktop 2.0" / `VARIANT_ID=dod-desktop` and `/etc/quorate/edition` `dod-desktop`: the
  updates image gives the shared installer the Desktop identity (`master/r3-dod-desktop-*.png`). The Quorate
  Desktop entry (Fedora + updates image) uses the same mechanism and was not booted separately.
* r4 (18:27): main 888f2ae (F1's review fixes) merged, both bases' RPMs rebuilt, the R1-012 build side
  (`/quorate-repo-fedora`: 10 packages, `/quorate-repo-el`: 11, only what the base's two editions name and need, no
  CIPHER). Menu OK; "Install Quorate Server 2.0": Anaconda 45.30 started, os-release "Quorate Server 2.0 (a Fedora
  Remix)" / `consumer-server`; "Install Quorate DOD Server 2.0 · FIPS": FIPS check passed, `fips_enabled=1`, Anaconda
  40.22 started, "Quorate DOD Server 2.0" / `dod-server`; on both, no file named `*cipher*` anywhere on the medium
  (`master/r4-*.png`).
* No kickstart touches a disk by itself: none has `clearpart`, `autopart`, `zerombr`, `part`, `reqpart`,
  `ignoredisk` or a `%pre`; the person picks the disk in the graphical installer and makes the administrator.
* Limits: write it in **DD mode** (Rufus ISO mode renames the volume, and every entry finds its files by the label);
  **Secure Boot off** for the DOD entries (Fedora's shim does not trust AlmaLinux kernels; chainloading AlmaLinux's
  own shim from the ESP is the way to keep it on, not done); **online installs** (network needed); CIPHER only with
  `--with-cipher` (review R1-012).
* ARM Master: same script; needs the aarch64 installers (`./build.sh --edition consumer-server|dod-server --arch
  aarch64`, lorax under qemu-user emulation, hours here) - only the dry run was done (`./build.sh --master --arch
  aarch64 --dry-run`: the four entries are planned; missing: both aarch64 installers and the EL aarch64 repository).
  The EFI boot image is replaced in the tree when an aarch64 installer keeps it as `images/efiboot.img`, appended
  otherwise (untested on aarch64). Dual-arch medium (BOOTX64.EFI and
  BOOTAA64.EFI on one ESP, two menus): not done; it needs both arches' installers on one medium (~4.5 GB) and an ESP
  holding both GRUBs.

### Master r5 (x86_64, 27 Nov 2026)

`out/Quorate-2.0-Master-x86_64-r5.iso`, 3362848768 bytes, sha256
`7cbb54585d9f6267b7a8e6678c7529daea3710d8bffac8a6c3e259006d17b3e6`, volume `Quorate-2-Master-x86_64-r5`. Built from main
(H1's hardware package, M5's one-stick layout, quorate-update), packages release `1.20261127035450`, with CIPHER 0.20.1
on the DOD entries (`--with-cipher`: SEVA-only medium). Each installer nested as its own ISO
(`/x86_64/<fedora|el>/installer.iso`), an updates image for every entry (identity, quorate-hardware's installer files,
Wi-Fi/Bluetooth firmware), the firmware packages of each base on the stick (`/firmware/fedora` 16 packages,
`/firmware/el` 14, signatures checked).

Checked in QEMU (OVMF, TCG, the image attached as a **USB stick**, as Rufus writes it):
* The menu: the four editions, Test options, UEFI settings.
* **DOD Desktop**: boots to the installer; `fips_enabled=1`, `/etc/quorate/edition` = dod-desktop, the nested
  installer ISO is `/run/install/repo`, the updates image applied (`PRETTY_NAME="Quorate DOD Desktop 2.0"`).
  quorate-hw-power ran before systemd-logind (monotonic 161.8 s vs 201.8 s); `/run/systemd/logind.conf.d` ignores lid,
  suspend and hibernate keys and idle; `/run/systemd/sleep.conf.d`: AllowSuspend/Hibernation/SuspendThenHibernate/
  HybridSleep=no; `90-quorate-usb4.rules` loaded. No gpt-auto-root timeout (r4 had one as a USB stick).
* **Consumer Desktop**: boots to Anaconda 45.30 for Quorate OS 2.0; quorate-hw-power ran (no sleep in the installer).
* Fixed while building: master.sh gave dnf5 `--skip-unavailable` before `download` (dnf5 takes it after).

Not checked: an install to disk and first boot (hours under TCG), real USB4 enclosures, the AMD resume fix on the
495 Max, Secure Boot (DOD entries need it off), the aarch64 Master (not built: the aarch64 installers need hours of
emulation).

### Master r5 rehearsal on a home server (KVM, 30 Nov 2026)

Before moving a Fedora 44 home server that is also the network's router to Consumer Server, the r5 stick image was
installed in a throwaway VM on it (KVM, OVMF, the image as a read-only USB stick, the
Master's own Quorate Server kernel arguments, a kickstart with the disk and administrator answers): two ports, WAN on
QEMU user networking, LAN on an isolated socket network with a Fedora 45 cloud VM as a home device.

* Install from the stick: 871 packages (Fedora 45 from the mirrors, Quorate from the stick), 4 minutes; first start:
  `Quorate OS 2.0 (Server, a Fedora Remix)`, edition consumer-server, quorate-firstboot ready, Cockpit answers.
* Router mode (`quorate-setup apply`, firewall then network, from the LAN side): DHCP (quorate-dhcp, a reservation),
  AdGuard Home on :53, zones quorate-wan (masquerade) / quorate-lan, Keep within 3 minutes; the safety check refused
  the change while the session came in on the WAN side (correct). Survives a reboot.
* Found and fixed: **no internet for the devices in router mode** (Docker had left iptables' FORWARD policy at DROP:
  `ip-forward-no-drop` + policy ACCEPT, `Network.docker_forwarding`); **quorate-update.timer off on every install**
  (`80-quorate.preset` did not enable it, so the kickstart's `systemctl preset` switched it off); **docker0 offered as
  the default "Port to your devices"** and counted as a port (`network.real_port`). Tests for all three.
* Seen, not changed: the updates image did not load (`/dev/sda1: Can't open blockdev`; the stick was attached
  read-only, the r5 USB test with a writable stick loaded it); NetworkManager-wait-online fails on the first start
  while the second port has no DHCP (gone once router mode is on); mcelog fails in a VM.

## 4. Bugs found by running it, and fixed

| Where (owner) | Bug | Fix |
|---|---|---|
| `rpms/quorate-desktop-dod.spec` (I2/U3) | `install` into `splash/images/` and `sddm/.../assets/`, folders that only existed in U3's worktree: the spec did not build on any base | `install -D` |
| `build/inside.sh` (I2) | specs' BuildRequires were never installed (librsvg2-tools, Qt 6 for the DOD banner): builds only worked by luck | `dnf builddep` per spec from the edition's repositories |
| all specs (I2) | rpmlint errors: descriptions over 79 columns, summaries too long, British spelling, scripts without the execute bit, no changelog (cockpit-branding), duplicated files (logos on EL) | fixed in the specs; rpmlint now runs in every build |
| `src/cockpit/quorate/app.js` (U6) | after any page load the Control Center said "Administrative access needed" until *Check again* was pressed: it waited for `Superuser.Current == "root"`, but Cockpit reports the bridge (`sudo`) | any value but `none`/`init` |
| `src/cockpit/quorate/pages/storage.js` (U6) | the Storage page crashed ("insertBefore ... not of type Node") on its second render when there is no media drive: the text `/data/<name>` in an htm template is parsed as a `<name>` element | the placeholder is interpolated text |
| `src/cockpit/branding/quorate/quorate-login.css` (U6) | Cockpit loads `branding.css` in its shell too; `html { block-size: auto }` shrank the whole Cockpit shell to its content height (a dark band under it) | scoped to the login page (`html:has(> body.login-pf)`) |
| `src/quorate/cli.py` (I1) | a failing `action` wrote its `{"error"}` JSON to stdout only; Cockpit's spawn rejects with stderr, so pages said just "Error" | the message also goes to stderr |
| `src/quorate/gateway.py` (I1) | on a kernel without IPv6 (`ipv6.disable=1`) the distribution's `nginx.conf` (`listen [::]:80`) stops nginx; the gateway's apply failed | its `listen [::]` lines are commented out (with a backup) when IPv6 is off |
| `editions/` (I1) | `quorate-cockpit-branding` was in no edition; the `ai-drivers` fragment was in no edition; `network` stack listed twice | added to `core`; `ai-drivers` in all four; the duplicate removed |
| `rpms/quorate-logos(-dod).spec` (I2/U2) | EL 10's `plymouth-theme-spinner` ships its own `spinner/watermark.png`: rpm file conflict, **every DOD install would fail** at the package step | not shipped on EL >= 10 |
| `editions/fragments/desktop-consumer.yaml` (I1) | a KDE group pulls `toolbox`, which needs Podman (excluded): the Quorate Desktop package set did not resolve | `toolbox` excluded |
| `build/master.sh` (I2) | first Master: DOD entries stop at the FIPS integrity check | AlmaLinux installer at the medium's root |
| `build/inside.sh` (I2, review R1-012) | the CIPHER package went into every image's repository | DOD editions only, or `--with-cipher` |
| `build/inside.sh`, `build/editions.py` (I2, review R1-012) | every built package went into every image's repository (other editions' identities and desktops, debuginfo) | `editions.py repo-select`: only what the edition names and needs; everything in `all-rpms/` for the Master and the live test; a consumer build stops next to a CIPHER kit unless `--allow-cipher-kit`/`--with-cipher` |
| `rpms/quorate-desktop-dod.spec` (U6, after F1's merge) | the notices moved to `quorate-notices`, but the spec still owned `%dir /usr/share/quorate`, which nothing made any more: did not build on either base | the `%dir` line removed (quorate-notices owns it) |
| `rpms/quorate-notices.spec` (U6) | description lines over 79 columns: rpmlint error, the build stops | wrapped |
| `editions/fragments/desktop-dod.yaml` (I1) | `kaccounts-integration-qt6` was excluded with the account providers, but `plasma-desktop` and `kf6-purpose` need it: the DOD Desktop package set did not resolve | only `kaccounts-providers` stays out |
| `rpms/quorate-desktop-dod.spec` (I2/U3) | Firefox on EL requires `redhat-indexhtml`, which the excludes leave out (the vendor's start page): unresolvable | the package provides `redhat-indexhtml` with a plain Quorate start page and conflicts with the vendor ones |

## 5. Not done / open

* The four edition ISOs of 19:15-19:41 were checked statically (installer identity, repository contents), not booted
  again; their boot path is the one booted through the Masters and the first edition ISOs. Master r4 does not have
  c3c9718 (the DOD branding import); r5 would.
* Secure Boot for the Master's DOD entries (chainloading AlmaLinux's shim), a dual-arch Master, and an aarch64 Master
  (needs both aarch64 installers: hours under emulation here) are not done.
* From Jim's real-machine test of r3/r4 (Ryzen AI Max+ 495, reported by the coordinator; fixes are another agent's):
  on an installed DOD Desktop, keyboard, mouse and USB drives are gone after suspend (the known Strix Halo xHCI
  failure on s2idle resume; the D3cold delay fix is not in EL 10's 6.12 kernel); neither installer authorises USB4
  devices, so a USB4 NVMe enclosure cannot be the install target; neither installer blocks suspend.
* Cleanup after the tests: the `quorate-live-*` images and the build cache only they used are removed; the live test
  builds them again (~10 minutes per base).
* A full unattended install in QEMU and first boot: not attempted (TCG on 2 shared CPUs did not even finish drawing the
  web installer in 40 minutes; an install would take hours).
* fapolicyd enforce with Docker (the sandbox cannot start fapolicyd).
* Offline images: the extras are wired (driver pack with NVIDIA's licence, BC-FIPS jars, AI pack, GB10 repository;
  ISO level 3 is mkksiso's own) but no offline image was built (disk).
